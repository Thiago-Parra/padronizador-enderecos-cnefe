"""Janela temporária de produção. Execute com python -m deployment.aws.snap_window."""

import argparse
import json
import time
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from pathlib import Path

from deployment.aws.snapstart import image

NAME = "cnefe-national-snap"
REGION = "us-east-2"
ZONE = "America/Sao_Paulo"
SPACE = "thiagoparra/padronizador-enderecos-cnefe-ui"


def cutoff(day):
    # O argumento é o último dia completo em Brasília (UTC-3).
    return datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC, hour=3) + timedelta(days=1)


def policy(*statements):
    return json.dumps(dict(Version="2012-10-17", Statement=list(statements)))


def allow(service, actions, resource, **kwargs):
    return dict(
        Effect="Allow", Action=[service + ":" + a for a in actions.split()], Resource=resource, **kwargs
    )


def role(iam, name, service, permissions, conditions=None):
    trust = policy(
        dict(
            Effect="Allow",
            Principal={"Service": service + ".amazonaws.com"},
            Action="sts:AssumeRole",
            **(conditions or {}),
        )
    )
    try:
        result = iam.create_role(RoleName=name, AssumeRolePolicyDocument=trust)
    except iam.exceptions.EntityAlreadyExistsException:
        result = iam.get_role(RoleName=name)
        if result["Role"]["AssumeRolePolicyDocument"] != json.loads(trust):
            raise RuntimeError("Confiança IAM inesperada")
    iam.put_role_policy(RoleName=name, PolicyName="SnapWindow", PolicyDocument=permissions)
    return result["Role"]["Arn"]


def schedule(session, stack_id, end):
    account = stack_id.split(":")[4]
    group = f"arn:aws:scheduler:{REGION}:{account}:schedule-group/default"
    arn = role(
        session.client("iam"),
        NAME + "-stop",
        "scheduler",
        policy(allow("cloudformation", "DeleteStack", stack_id)),
        {"Condition": {"StringEquals": {"aws:SourceAccount": account, "aws:SourceArn": group}}},
    )
    scheduler = session.client("scheduler")
    expression = (end - timedelta(hours=3) + timedelta(minutes=5)).strftime("at(%Y-%m-%dT%H:%M:%S)")
    name = NAME + "-" + end.strftime("%Y%m%d")
    target = {
        "Arn": "arn:aws:scheduler:::aws-sdk:cloudformation:deleteStack",
        "RoleArn": arn,
        "Input": json.dumps({"StackName": stack_id}),
        "RetryPolicy": {"MaximumEventAgeInSeconds": 3600, "MaximumRetryAttempts": 8},
    }
    time.sleep(12)
    scheduler.create_schedule(
        Name=name,
        ScheduleExpression=expression,
        ScheduleExpressionTimezone=ZONE,
        FlexibleTimeWindow={"Mode": "OFF"},
        ActionAfterCompletion="DELETE",
        Target=target,
    )
    verify_schedule(session, stack_id, end)


def verify_schedule(session, stack_id, end):
    name = NAME + "-" + end.strftime("%Y%m%d")
    actual = session.client("scheduler").get_schedule(Name=name)
    expected = (end - timedelta(hours=3) + timedelta(minutes=5)).strftime("at(%Y-%m-%dT%H:%M:%S)")
    if (
        actual["State"] != "ENABLED"
        or actual["ScheduleExpression"] != expected
        or actual["ScheduleExpressionTimezone"] != ZONE
        or actual["Target"]["Arn"] != "arn:aws:scheduler:::aws-sdk:cloudformation:deleteStack"
        or json.loads(actual["Target"]["Input"]) != {"StackName": stack_id}
    ):
        raise RuntimeError("Agendamento divergente")
    print(name, expected, ZONE, flush=True)


def prepare(session, end):
    cf = session.client("cloudformation")
    iam = session.client("iam")
    client = session.client("lambda")
    src = client.get_function(FunctionName="cnefe-national-api")
    cfg = src["Configuration"]
    dest = cfg["FunctionArn"].rsplit(":", 1)[0] + ":" + NAME
    if cfg["State"] != "Active" or cfg["MemorySize"] != 3008 or cfg["EphemeralStorage"]["Size"] != 512:
        raise ValueError("Perfil nacional inesperado")
    arn = role(
        iam,
        NAME + "-deploy",
        "cloudformation",
        policy(
            allow(
                "iam",
                "PassRole",
                cfg["Role"],
                Condition={"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}},
            ),
            allow(
                "lambda",
                "CreateFunction GetFunction GetFunctionConfiguration DeleteFunction PublishVersion ListVersionsByFunction CreateAlias GetAlias DeleteAlias ListAliases CreateFunctionUrlConfig GetFunctionUrlConfig DeleteFunctionUrlConfig TagResource UntagResource ListTags GetPolicy ListProvisionedConcurrencyConfigs",
                [dest, dest + ":*"],
            ),
            allow(
                "ecr",
                "BatchGetImage GetDownloadUrlForLayer GetRepositoryPolicy",
                dest.split(":function:")[0].replace(":lambda:", ":ecr:")
                + ":repository/padronizador-enderecos-cnefe",
            ),
        ),
    )
    uri = src["Code"]["ResolvedImageUri"]
    with ExitStack() as rollback:
        optimized = image(session.client("ecr"), uri, NAME + "-" + end.strftime("%Y%m%d"), rollback)
        params = {
            "ImageUri": optimized,
            "ExecutionRole": cfg["Role"],
            "LogGroup": cfg["LoggingConfig"]["LogGroup"],
        }
        time.sleep(8)
        stack_id = cf.create_stack(
            StackName=NAME,
            RoleARN=arn,
            TemplateBody=Path(__file__).with_name("snapstart.yaml").read_text(encoding="utf8"),
            Parameters=[dict(ParameterKey=k, ParameterValue=v) for k, v in params.items()],
            Tags=[dict(Key="Project", Value="Padronizador Enderecos CNEFE")],
            TimeoutInMinutes=30,
        )["StackId"]
        print("Pilha em criação", flush=True)
        try:
            schedule(session, stack_id, end)
        except Exception:
            cf.delete_stack(StackName=stack_id)
            raise
        rollback.pop_all()
    cf.get_waiter("stack_create_complete").wait(
        StackName=stack_id, WaiterConfig={"Delay": 10, "MaxAttempts": 185}
    )
    print("Pilha criada")


def route(session, end, active):
    """Conserva os destinos originais. Os clientes reavaliam o prazo a cada requisição."""
    from huggingface_hub import HfApi

    from deployment.check import national_check, smoke
    from deployment.sqs.deploy import render

    cf = session.client("cloudformation")
    client = session.client("lambda")
    iam = session.client("iam")
    hf = HfApi()
    base = client.get_function_url_config(FunctionName="cnefe-national-api")["FunctionUrl"].rstrip("/")
    if hf.get_space_variables(SPACE)["CNEFE_AWS_API_URL"].value.rstrip("/") != base:
        raise RuntimeError("Destino de retorno divergente")
    until = str(int(end.timestamp())) if active else "0"
    alias = ""
    if active:
        stack = cf.describe_stacks(StackName=NAME)["Stacks"][0]
        verify_schedule(session, stack["StackId"], end)
        alias = client.get_alias(FunctionName=NAME, Name="live")["AliasArn"]
        cfg = client.get_function_configuration(FunctionName=alias)
        info = client.get_function_url_config(FunctionName=NAME, Qualifier="live")
        if cfg["SnapStart"]["OptimizationStatus"] != "On" or info["AuthType"] != "AWS_IAM":
            raise RuntimeError("URL ou otimização inadequada")
        endpoint = info["FunctionUrl"].rstrip("/")
        smoke(endpoint)
        national_check(endpoint, False)
        iam.put_user_policy(
            UserName="cnefe-streamlit-invoke",
            PolicyName="SnapWindow",
            PolicyDocument=policy(
                allow(
                    "lambda",
                    "InvokeFunctionUrl",
                    alias,
                    Condition={"StringEquals": {"lambda:FunctionUrlAuthType": "AWS_IAM"}},
                ),
                allow(
                    "lambda",
                    "InvokeFunction",
                    alias,
                    Condition={"Bool": {"lambda:InvokedViaFunctionUrl": "true"}},
                ),
            ),
        )
        iam.put_role_policy(
            RoleName="cnefe-sqs-worker",
            PolicyName="SnapWindow",
            PolicyDocument=policy(allow("lambda", "InvokeFunction", alias)),
        )
    batches = cf.describe_stacks(StackName="cnefe-batches")["Stacks"][0]
    params = {p["ParameterKey"]: p["ParameterValue"] for p in batches["Parameters"]}
    if (
        params["ApiArn"]
        != client.get_function_configuration(FunctionName="cnefe-national-api")["FunctionArn"]
    ):
        raise RuntimeError("Destino SQS divergente")
    params.update(SnapArn=alias, SnapUntil=until)
    try:
        cf.update_stack(
            StackName="cnefe-batches",
            TemplateBody=render(),
            Parameters=[dict(ParameterKey=k, ParameterValue=v) for k, v in params.items()],
        )
    except cf.exceptions.ClientError as error:
        if "No updates are to be performed" not in str(error):
            raise
    cf.get_waiter("stack_update_complete").wait(
        StackName="cnefe-batches", WaiterConfig={"Delay": 10, "MaxAttempts": 90}
    )
    print("Destino do consumidor verificado", flush=True)
    if active:
        hf.add_space_variable(SPACE, "CNEFE_SNAP_URL", endpoint)
    hf.add_space_variable(SPACE, "CNEFE_SNAP_UNTIL", until)
    print("Janela do Space configurada", until, flush=True)


def main():
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["preparar", "verificar", "ativar", "reverter"])
    parser.add_argument("--ultimo-dia", required=True)
    args = parser.parse_args()
    end = cutoff(args.ultimo_dia)
    if args.command != "reverter" and not timedelta(minutes=30) < end - datetime.now(UTC) < timedelta(days=6):
        raise ValueError("Janela fora do intervalo permitido")
    session = boto3.Session(region_name=REGION)
    plan = session.client("freetier").get_account_plan_state()
    if plan["accountPlanType"] != "FREE" or plan["accountPlanStatus"] != "ACTIVE":
        raise RuntimeError("Plano inesperado")
    if args.command == "preparar":
        prepare(session, end)
    elif args.command in ("ativar", "reverter"):
        route(session, end, args.command == "ativar")
    else:
        stack = session.client("cloudformation").describe_stacks(StackName=NAME)["Stacks"][0]
        verify_schedule(session, stack["StackId"], end)


if __name__ == "__main__":
    main()
