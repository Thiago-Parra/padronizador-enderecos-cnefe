import json

import boto3

iam = boto3.client("iam")
acc = boto3.client("sts").get_caller_identity()["Account"]

region = ":us-east-2:" + acc + ":"
fn = "arn:aws:lambda" + region + "function:cnefe-sqs-worker"
logs = "arn:aws:logs" + region + "log-group:/aws/lambda/cnefe-sqs-worker"
queue = "arn:aws:sqs" + region + "cnefe-async-"


def policy(*statements):
    return json.dumps(dict(Version="2012-10-17", Statement=list(statements)))


def allow(service, actions, res, **kw):
    return dict(Effect="Allow", Action=[service + ":" + x for x in actions.split()], Resource=res, **kw)


def create(name, svc, perms):
    trust = policy(
        dict(Effect="Allow", Principal=dict(Service=svc + ".amazonaws.com"), Action="sts:AssumeRole")
    )
    role = iam.create_role(RoleName=name, AssumeRolePolicyDocument=trust)["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName="CnefeSqs", PolicyDocument=perms)
    print(name)
    return role


worker = create(
    "cnefe-sqs-worker",
    "lambda",
    policy(
        allow("logs", "CreateLogStream PutLogEvents", logs + ":*"),
        allow("sqs", "ReceiveMessage DeleteMessage GetQueueAttributes", queue + "input.fifo"),
        allow("sqs", "SendMessage", queue + "output.fifo"),
        allow("lambda", "InvokeFunction", fn.replace("sqs-worker", "national-api")),
    ),
)
create(
    "cnefe-sqs-cloudformation",
    "cloudformation",
    policy(
        allow(
            "logs",
            "CreateLogGroup DeleteLogGroup PutRetentionPolicy ListTagsForResource TagResource UntagResource TagLogGroup ListTagsLogGroup",
            [logs, logs + ":*"],
        ),
        allow(
            "logs", "DescribeLogGroups", "*", Condition={"StringEquals": {"aws:RequestedRegion": "us-east-2"}}
        ),
        allow(
            "sqs",
            "CreateQueue GetQueueUrl GetQueueAttributes SetQueueAttributes TagQueue UntagQueue ListQueueTags DeleteQueue",
            [queue + x + ".fifo" for x in ["input", "output", "dead"]],
        ),
        allow(
            "iam",
            "PassRole",
            worker,
            Condition={"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}},
        ),
        allow(
            "lambda",
            "CreateFunction UpdateFunctionCode UpdateFunctionConfiguration GetFunction GetFunctionConfiguration DeleteFunction TagResource UntagResource ListTags",
            fn,
        ),
        allow(
            "lambda",
            "CreateEventSourceMapping UpdateEventSourceMapping DeleteEventSourceMapping",
            "*",
            Condition={"ArnEquals": {"lambda:FunctionArn": fn}},
        ),
        allow(
            "lambda",
            "GetEventSourceMapping ListTags TagResource UntagResource",
            "arn:aws:lambda" + region + "event-source-mapping:*",
        ),
    ),
)
