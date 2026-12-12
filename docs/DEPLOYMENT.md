# Deployment

**Public URL:** https://vbjwiej8ec.execute-api.ap-south-1.amazonaws.com
(phone simulator at `/`, federation dashboard at `/dashboard`, capability matrix at `/languages`)

* Region: `ap-south-1` (Mumbai). AWS profile: `bolbahi-dev`. All resources tagged `Project=BolBahi`.
* Stacks: `CDKToolkit` (bootstrap), `BolBahiBuild` (ECR repositories, image builders, build-log bucket),
  `BolBahiApp` (VPC, ECS Fargate, internal ALB, API Gateway HTTP API + VPC link, DynamoDB, KMS, Secrets Manager,
  Lambda + EventBridge audit verifier, CloudWatch alarms, SNS, AWS Budget, CloudTrail).

## New-account restrictions hit during deployment, and the workaround for each

| Restriction (AWS's message) | Impact | What we did |
|---|---|---|
| Bedrock: `ValidationException: Operation not allowed` for every model in every region | No LLM fallback | Deterministic multilingual parser carries production; Bedrock path stays wired and switches on automatically when access is granted (`BEDROCK_ENABLED=auto`, re-checked every 5 min). |
| CodeBuild: "limit of concurrently running builds is 0" | Can't build images in CodeBuild | `scripts/build_images.py` builds on a one-shot EC2 instance (role from the build stack) that terminates itself. |
| CloudFront: "Your account must be verified before you can add new CloudFront resources" | No CDN, no edge WebSockets | Public HTTPS via **API Gateway HTTP API → VPC link → internal ALB**; the container serves the SPA. HTTP APIs don't proxy WebSockets, so the browser uploads each utterance over HTTPS when you stop speaking (no live partial captions). The CloudFront + WebSocket path is in the CDK (`-c useCloudFront=true`) for after verification. |

To lift them: open AWS Support (Account and billing) and ask for (1) CloudFront account verification,
(2) Bedrock model access / the "Operation not allowed" restriction, (3) a CodeBuild concurrency quota above 0.
For Anthropic models, also submit the Bedrock model-access use-case form.

## Redeploy

```bash
cd frontend && npm run build && rm -rf ../backend/static && cp -r dist ../backend/static
cd ../infra
npx cdk deploy BolBahiBuild --profile bolbahi-dev --outputs-file outputs-build.json
python ../scripts/build_images.py --tag v4 --targets backend      # or backend,tts
npx cdk deploy BolBahiApp --profile bolbahi-dev -c imageTag=v4 -c ttsImageTag=v2 \
   -c existingKeyArn=arn:aws:kms:ap-south-1:537751920777:key/a7765cda-37cf-406f-b2ee-ac373c32228d
```

`existingKeyArn` adopts the retained DynamoDB table `bolbahi` and its KMS key (both `RETAIN` with deletion protection,
so financial records survive any stack rollback).

## Pause / resume to save money

```bash
aws ecs update-service --cluster bolbahi --service bolbahi --desired-count 0 --profile bolbahi-dev --region ap-south-1
aws ecs update-service --cluster bolbahi --service bolbahi --desired-count 1 --profile bolbahi-dev --region ap-south-1
```
The voice sidecar needs about 2 minutes after a resume to load its nine models.
