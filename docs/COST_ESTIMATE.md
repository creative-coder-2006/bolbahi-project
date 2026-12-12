# AWS cost estimate (ap-south-1, on-demand, December 2026)

Prices are AWS public list prices for Mumbai as published at the time of writing; check the
[AWS Pricing Calculator](https://calculator.aws/) before relying on them. A budget
(`bolbahi-monthly`) emails at 50 %, 80 %, 100 % actual and 100 % forecast.

## Always-on (the deployed demo)

| Item | Sizing | Approx. / month |
|---|---|---|
| ECS Fargate (x86) | 1 task, 2 vCPU, 6 GB, 24×7 | ~$90 |
| Application Load Balancer | 1 ALB, low LCU | ~$18 |
| CloudFront | < 10 GB transfer | ~$1 |
| DynamoDB on-demand + PITR | < 1 GB, < 1M requests | ~$1 |
| KMS customer-managed key | 1 key | $1 |
| Secrets Manager | 2 secrets | $0.80 |
| CloudWatch Logs (30-day retention), alarms | | ~$2 |
| CloudTrail (management events, first trail) + S3 | | ~$0.50 |
| ECR storage | ~3 GB | ~$0.30 |
| **Fixed subtotal** | | **≈ $115 / month (≈ $3.8 / day)** |

No NAT gateway (tasks run in public subnets with security groups) and DynamoDB uses a free gateway endpoint.

## Per-use

| Item | Unit price | Per 30-minute SHG meeting (~40 utterances, ~4 min of speech, ~40 replies) |
|---|---|---|
| Amazon Transcribe Streaming | ~$0.024 / min (15 s minimum per request) | ~$0.25 |
| Amazon Polly neural (hi/en replies only) | $16 / 1M characters | ~$0.05 |
| Self-hosted MMS-TTS (other 9 languages) | inside the Fargate task | $0 extra |
| Bedrock Claude Haiku 4.5 (only when the lexicon is unsure) | per token | < $0.01 |
| **Per meeting** | | **≈ $0.30** |

## Reducing cost after the competition

* Scale the ECS service to 0 when not demonstrating: `aws ecs update-service --cluster bolbahi --service bolbahi --desired-count 0` (fixed cost drops to ≈ $20/month, mostly the ALB).
* Fargate Spot for non-demo periods (~70 % cheaper, can be interrupted).
* At scale, batch Transcribe for recorded meetings is cheaper than streaming, and one TTS task can serve many groups.
