"""Cliente privado de fila compartilhada. Um coletor grava resultados por job_id."""

import argparse
import json
from pathlib import Path
from uuid import UUID, uuid4


def url(client, name):
    return client.get_queue_url(QueueName=f"cnefe-async-{name}.fifo")["QueueUrl"]


def submit(client, batch, job):
    from address_standardizer.schemas import BatchInput

    data = BatchInput.model_validate(batch).model_dump()
    body = json.dumps({"job_id": str(UUID(job)), "lote": data}, ensure_ascii=False)
    if len(body.encode()) > 65536:
        raise ValueError("Lote maior que 64 KiB")
    client.send_message(
        QueueUrl=url(client, "input"),
        MessageBody=body,
        MessageGroupId="nacional",
        MessageDeduplicationId=job,
    )


def collect(client, folder, wait=20):
    queue = url(client, "output")
    response = client.receive_message(QueueUrl=queue, WaitTimeSeconds=wait, MaxNumberOfMessages=1)
    for message in response.get("Messages", []):
        data = json.loads(message["Body"])
        job = str(UUID(data["job_id"]))
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{job}.json"
        # Gravação atômica antes do ACK. Uma reentrega mantém o primeiro resultado.
        if not target.exists():
            temp = folder / f"{job}-{uuid4()}.tmp"
            temp.write_text(message["Body"], encoding="utf-8")
            temp.replace(target)
        client.delete_message(QueueUrl=queue, ReceiptHandle=message["ReceiptHandle"])
        return target
    return None


if __name__ == "__main__":
    import boto3

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    send = commands.add_parser("enviar")
    send.add_argument("arquivo", type=Path)
    send.add_argument("--job", type=UUID, default=uuid4())
    commands.add_parser("coletar")
    commands.add_parser("status")
    args = parser.parse_args()
    client = boto3.client("sqs", region_name="us-east-2")
    if args.command == "enviar":
        print("job_id", args.job, flush=True)
        submit(client, json.loads(args.arquivo.read_text(encoding="utf-8-sig")), str(args.job))
        print("Enviado")
    elif args.command == "coletar":
        print(collect(client, Path("results/sqs")) or "Nenhum resultado disponível")
    else:
        for name in ("input", "output", "dead"):
            stats = client.get_queue_attributes(
                QueueUrl=url(client, name),
                AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"],
            )
            print(name, stats["Attributes"])
