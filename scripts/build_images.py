"""Build and push BolBahi container images inside AWS on a one-shot EC2 instance.

Used because new AWS accounts start with a CodeBuild concurrency quota of 0. The
instance downloads the CDK source asset from S3, builds both images (the Indic TTS
image bakes the open-weight models in), pushes to ECR, uploads its log to S3 and
terminates itself (InstanceInitiatedShutdownBehavior=terminate).

Usage: python scripts/build_images.py --tag v1 [--targets backend,tts,llm]
"""
import argparse
import json
import sys
import time
from pathlib import Path

import boto3

ap = argparse.ArgumentParser()
ap.add_argument("--tag", required=True)
ap.add_argument("--targets", default="backend,tts")
ap.add_argument("--profile", default="bolbahi-dev")
ap.add_argument("--instance-type", default="t3.xlarge")
a = ap.parse_args()

out = json.loads((Path(__file__).resolve().parents[1] / "infra" / "outputs-build.json").read_text())["BolBahiBuild"]
s = boto3.Session(profile_name=a.profile, region_name="ap-south-1")
ec2, s3, ssm = s.client("ec2"), s.client("s3"), s.client("ssm")
ami = ssm.get_parameter(Name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64")["Parameter"]["Value"]
registry = out["BackendRepoUri"].split("/")[0]
log_key = f"builds/{a.tag}-{int(time.time())}.log"

user_data = f"""#!/bin/bash
exec > /var/log/bolbahi-build.log 2>&1
set -x
upload() {{ aws s3 cp /var/log/bolbahi-build.log s3://{out['BuildLogBucket']}/{log_key} --region ap-south-1; }}
trap 'echo BUILD_EXIT=$?; upload; shutdown -h now' EXIT
set -e
dnf install -y docker unzip
systemctl start docker
mkdir -p /build && cd /build
aws s3 cp s3://{out['SourceBucket']}/{out['SourceKey']} src.zip --region ap-south-1
unzip -q src.zip
aws ecr get-login-password --region ap-south-1 | docker login --username AWS --password-stdin {registry}
if echo "{a.targets}" | grep -q backend; then
  docker build -t {out['BackendRepoUri']}:{a.tag} backend && docker push {out['BackendRepoUri']}:{a.tag}
fi
upload
if echo "{a.targets}" | grep -q llm; then
  docker build -t {out['LlmRepoUri']}:{a.tag} llm-service && docker push {out['LlmRepoUri']}:{a.tag}
fi
upload
if echo "{a.targets}" | grep -q tts; then
  docker build -t {out['TtsRepoUri']}:{a.tag} tts-service && docker push {out['TtsRepoUri']}:{a.tag}
fi
echo BUILD_OK
"""

r = ec2.run_instances(
    ImageId=ami, InstanceType=a.instance_type, MinCount=1, MaxCount=1, UserData=user_data,
    IamInstanceProfile={"Arn": out["BuilderProfileArn"]}, InstanceInitiatedShutdownBehavior="terminate",
    BlockDeviceMappings=[{"DeviceName": "/dev/xvda", "Ebs": {"VolumeSize": 40, "VolumeType": "gp3", "DeleteOnTermination": True}}],
    MetadataOptions={"HttpTokens": "required"},
    TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Project", "Value": "BolBahi"},
                                                              {"Key": "Name", "Value": f"bolbahi-builder-{a.tag}"}]},
                       {"ResourceType": "volume", "Tags": [{"Key": "Project", "Value": "BolBahi"}]}],
)
iid = r["Instances"][0]["InstanceId"]
print(f"builder {iid} launched; log -> s3://{out['BuildLogBucket']}/{log_key}", flush=True)
t0 = time.time()
while True:
    time.sleep(30)
    st = ec2.describe_instances(InstanceIds=[iid])["Reservations"][0]["Instances"][0]["State"]["Name"]
    print(f"{int(time.time() - t0)}s {st}", flush=True)
    if st in ("terminated", "stopped"):
        break
    if time.time() - t0 > 3600:
        print("timeout; terminating", flush=True)
        ec2.terminate_instances(InstanceIds=[iid])
        sys.exit(2)
log = s3.get_object(Bucket=out["BuildLogBucket"], Key=log_key)["Body"].read().decode(errors="replace")
print("\n".join(log.splitlines()[-25:]))
sys.exit(0 if "BUILD_OK" in log else 1)
