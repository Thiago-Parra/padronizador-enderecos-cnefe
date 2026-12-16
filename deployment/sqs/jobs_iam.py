"""Configuração IAM dos trabalhos. Execute explicitamente após bootstrap.py."""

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


jobs = fn.replace("sqs-worker", "jobs")
bucket = "arn:aws:s3:::cnefe-jobs-" + acc + "-us-east-2"
table = "arn:aws:dynamodb" + region + "table/cnefe-jobs"
joblogs = logs.replace("sqs-worker", "jobs")
role = "arn:aws:iam::" + acc + ":role/cnefe-jobs"


def setup():
    trust = policy(
        dict(Effect="Allow", Principal=dict(Service="lambda.amazonaws.com"), Action="sts:AssumeRole")
    )
    try:
        iam.create_role(RoleName="cnefe-jobs", AssumeRolePolicyDocument=trust)
    except iam.exceptions.EntityAlreadyExistsException:
        assert iam.get_role(RoleName="cnefe-jobs")["Role"]["AssumeRolePolicyDocument"] == json.loads(trust)

    def grant(name, *entries):
        iam.put_role_policy(RoleName=name, PolicyName="CnefeJobs", PolicyDocument=policy(*entries))

    grant(
        "cnefe-jobs",
        allow("logs", "CreateLogStream PutLogEvents", joblogs + ":*"),
        allow("sqs", "SendMessage", queue + "input.fifo"),
        allow("dynamodb", "PutItem UpdateItem GetItem", table),
        allow("s3", "PutObject", bucket + "/*/entrada.csv"),
        allow("s3", "GetObject", bucket + "/*/resultado.csv"),
    )
    grant(
        "cnefe-sqs-worker",
        allow("dynamodb", "GetItem UpdateItem", table),
        allow("s3", "GetObject", bucket + "/*"),
        allow("s3", "PutObject", [bucket + "/*/*.json", bucket + "/*/resultado.csv"]),
    )
    grant(
        "cnefe-sqs-cloudformation",
        allow(
            "iam",
            "PassRole",
            role,
            Condition={"StringEquals": {"iam:PassedToService": "lambda.amazonaws.com"}},
        ),
        allow(
            "logs",
            "CreateLogGroup DeleteLogGroup PutRetentionPolicy ListTagsForResource TagResource UntagResource TagLogGroup ListTagsLogGroup",
            [joblogs, joblogs + ":*"],
        ),
        allow(
            "lambda",
            "CreateFunction UpdateFunctionCode UpdateFunctionConfiguration GetFunction GetFunctionConfiguration DeleteFunction TagResource UntagResource ListTags CreateFunctionUrlConfig GetFunctionUrlConfig UpdateFunctionUrlConfig DeleteFunctionUrlConfig",
            jobs,
        ),
        allow(
            "s3",
            "CreateBucket GetBucketLocation ListBucket GetBucketTagging PutBucketTagging GetEncryptionConfiguration PutEncryptionConfiguration PutBucketPublicAccessBlock GetBucketPublicAccessBlock GetLifecycleConfiguration PutLifecycleConfiguration GetBucketVersioning GetBucketOwnershipControls GetBucketAcl GetBucketPolicy GetBucketNotification GetBucketLogging GetBucketCORS GetBucketWebsite GetBucketRequestPayment GetAccelerateConfiguration GetReplicationConfiguration GetBucketObjectLockConfiguration GetBucketPolicyStatus GetBucketAbac TagResource UntagResource ListTagsForResource",
            bucket,
        ),
        allow(
            "dynamodb",
            "CreateTable DescribeTable UpdateTable DeleteTable DescribeTimeToLive UpdateTimeToLive ListTagsOfResource TagResource UntagResource DescribeContinuousBackups",
            table,
        ),
    )
    iam.put_user_policy(
        UserName="cnefe-streamlit-invoke",
        PolicyName="CnefeJobs",
        PolicyDocument=policy(
            allow(
                "lambda",
                "InvokeFunctionUrl",
                jobs,
                Condition={"StringEquals": {"lambda:FunctionUrlAuthType": "AWS_IAM"}},
            ),
            allow(
                "lambda", "InvokeFunction", jobs, Condition={"Bool": {"lambda:InvokedViaFunctionUrl": "true"}}
            ),
        ),
    )


if __name__ == "__main__":
    setup()
