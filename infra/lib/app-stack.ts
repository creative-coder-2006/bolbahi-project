import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as path from "path";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as ecs from "aws-cdk-lib/aws-ecs";
import * as ecr from "aws-cdk-lib/aws-ecr";
import * as elbv2 from "aws-cdk-lib/aws-elasticloadbalancingv2";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as kms from "aws-cdk-lib/aws-kms";
import * as iam from "aws-cdk-lib/aws-iam";
import * as logs from "aws-cdk-lib/aws-logs";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3deploy from "aws-cdk-lib/aws-s3-deployment";
import * as cloudfront from "aws-cdk-lib/aws-cloudfront";
import * as origins from "aws-cdk-lib/aws-cloudfront-origins";
import * as secrets from "aws-cdk-lib/aws-secretsmanager";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as events from "aws-cdk-lib/aws-events";
import * as targets from "aws-cdk-lib/aws-events-targets";
import * as cw from "aws-cdk-lib/aws-cloudwatch";
import * as cwActions from "aws-cdk-lib/aws-cloudwatch-actions";
import * as sns from "aws-cdk-lib/aws-sns";
import * as subs from "aws-cdk-lib/aws-sns-subscriptions";
import * as budgets from "aws-cdk-lib/aws-budgets";
import * as cloudtrail from "aws-cdk-lib/aws-cloudtrail";
import * as apigwv2 from "aws-cdk-lib/aws-apigatewayv2";
import * as apigwInt from "aws-cdk-lib/aws-apigatewayv2-integrations";

export interface AppProps extends cdk.StackProps {
  imageTag: string;
  ttsImageTag: string;
  llmImageTag?: string;   // set -> self-hosted LLM sidecar (task grows to 4 vCPU / 10 GB)
  originSecret: string;
  alertEmail: string;
  monthlyBudgetUsd: number;
  existingKeyArn?: string;
  /** CloudFront needs a verified account. Until then the public HTTPS entry is API Gateway. */
  useCloudFront: boolean;
}

export class BolBahiAppStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props: AppProps) {
    super(scope, id, props);

    // ---------------- security & data
    // The ledger table and its KMS key are RETAINED (financial records outlive any stack). If they already
    // exist (props.existingKeyArn), the stack adopts them instead of creating new ones.
    let key: kms.IKey;
    let table: dynamodb.ITable;
    if (props.existingKeyArn) {
      key = kms.Key.fromKeyArn(this, "DataKey", props.existingKeyArn);
      table = dynamodb.Table.fromTableAttributes(this, "Ledger", { tableName: "bolbahi", encryptionKey: key });
    } else {
      const k = new kms.Key(this, "DataKey", { alias: "alias/bolbahi-data", enableKeyRotation: true,
        description: "BolBahi financial records + logs", removalPolicy: cdk.RemovalPolicy.RETAIN });
      k.addToResourcePolicy(new iam.PolicyStatement({
        principals: [new iam.ServicePrincipal(`logs.${this.region}.amazonaws.com`)],
        actions: ["kms:Encrypt*", "kms:Decrypt*", "kms:ReEncrypt*", "kms:GenerateDataKey*", "kms:Describe*"],
        resources: ["*"],
      }));
      key = k;
      table = new dynamodb.Table(this, "Ledger", {
        tableName: "bolbahi", partitionKey: { name: "PK", type: dynamodb.AttributeType.STRING },
        sortKey: { name: "SK", type: dynamodb.AttributeType.STRING }, billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
        encryption: dynamodb.TableEncryption.CUSTOMER_MANAGED, encryptionKey: k,
        pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
        deletionProtection: true, removalPolicy: cdk.RemovalPolicy.RETAIN,
      });
    }

    const originSecret = new secrets.Secret(this, "OriginSecret", {
      secretName: "bolbahi/origin-verify", secretStringValue: cdk.SecretValue.unsafePlainText(props.originSecret),
      description: "Shared header value: only CloudFront may reach the ALB",
    });
    const pinPepper = new secrets.Secret(this, "PinPepper", {
      secretName: "bolbahi/pin-pepper", generateSecretString: { excludePunctuation: true, passwordLength: 40 },
    });

    // ---------------- network (public subnets only: no NAT gateway cost)
    const vpc = new ec2.Vpc(this, "Vpc", { maxAzs: 2, natGateways: 0,
      subnetConfiguration: [{ name: "public", subnetType: ec2.SubnetType.PUBLIC, cidrMask: 24 }] });
    vpc.addGatewayEndpoint("DdbEndpoint", { service: ec2.GatewayVpcEndpointAwsService.DYNAMODB });

    // ---------------- compute
    const cluster = new ecs.Cluster(this, "Cluster", { vpc, clusterName: "bolbahi" });
    const logGroup = new logs.LogGroup(this, "Logs", { logGroupName: "/bolbahi/app", retention: logs.RetentionDays.ONE_MONTH,
      encryptionKey: key, removalPolicy: cdk.RemovalPolicy.DESTROY });

    const withLlm = !!props.llmImageTag;
    const task = new ecs.FargateTaskDefinition(this, "Task", { cpu: withLlm ? 4096 : 2048, memoryLimitMiB: withLlm ? 10240 : 6144,
      runtimePlatform: { cpuArchitecture: ecs.CpuArchitecture.X86_64, operatingSystemFamily: ecs.OperatingSystemFamily.LINUX } });
    table.grantReadWriteData(task.taskRole);
    task.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["transcribe:StartStreamTranscription", "transcribe:StartStreamTranscriptionWebSocket", "polly:SynthesizeSpeech",
        "translate:TranslateText", "transcribe:ListVocabularies"],
      resources: ["*"],
    }));
    task.taskRole.addToPrincipalPolicy(new iam.PolicyStatement({
      actions: ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream", "bedrock:Converse"],
      resources: [`arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-4-5*`,
        `arn:aws:bedrock:*:${this.account}:inference-profile/*anthropic.claude-haiku-4-5*`],
    }));

    const backendRepo = ecr.Repository.fromRepositoryName(this, "BackendRepo", "bolbahi-backend");
    const ttsRepo = ecr.Repository.fromRepositoryName(this, "TtsRepo", "bolbahi-indic-tts");

    const tts = task.addContainer("indic-tts", {
      image: ecs.ContainerImage.fromEcrRepository(ttsRepo, props.ttsImageTag), memoryReservationMiB: 3072,
      logging: ecs.LogDrivers.awsLogs({ logGroup, streamPrefix: "tts" }), portMappings: [{ containerPort: 8001 }],
      environment: { TTS_THREADS: "2" }, essential: true,
      healthCheck: { command: ["CMD-SHELL", "python -c \"import urllib.request;urllib.request.urlopen('http://127.0.0.1:8001/health')\""],
        startPeriod: cdk.Duration.seconds(240), interval: cdk.Duration.seconds(30), retries: 5 },
    });
    const api = task.addContainer("api", {
      image: ecs.ContainerImage.fromEcrRepository(backendRepo, props.imageTag), memoryReservationMiB: 1024,
      logging: ecs.LogDrivers.awsLogs({ logGroup, streamPrefix: "api" }), portMappings: [{ containerPort: 8000 }],
      environment: { TABLE_NAME: table.tableName, AWS_REGION: this.region, INDIC_TTS_URL: "http://127.0.0.1:8001",
        BEDROCK_ENABLED: "auto", BEDROCK_MODEL_ID: "in.anthropic.claude-haiku-4-5-20251001-v1:0" },
      secrets: { ORIGIN_VERIFY_SECRET: ecs.Secret.fromSecretsManager(originSecret),
        PIN_PEPPER: ecs.Secret.fromSecretsManager(pinPepper) },
      essential: true,
    });
    api.addContainerDependencies({ container: tts, condition: ecs.ContainerDependencyCondition.START });
    if (withLlm) {
      // Qwen2.5-3B-Instruct (GGUF Q4_K_M) on llama.cpp: intent fallback that keeps everything inside the account.
      const llmRepo = ecr.Repository.fromRepositoryName(this, "LlmRepo", "bolbahi-llm");
      const llm = task.addContainer("llm", {
        image: ecs.ContainerImage.fromEcrRepository(llmRepo, props.llmImageTag!), memoryReservationMiB: 3072,
        logging: ecs.LogDrivers.awsLogs({ logGroup, streamPrefix: "llm" }), portMappings: [{ containerPort: 8090 }],
        environment: { LLAMA_ARG_THREADS: "2" },
        essential: false,   // if it dies, the lexicon parser keeps the line working
      });
      api.addEnvironment("LOCAL_LLM_URL", "http://127.0.0.1:8090");
      api.addEnvironment("LOCAL_LLM_MODEL", "qwen2.5-3b-instruct-q4_k_m");
      api.addContainerDependencies({ container: llm, condition: ecs.ContainerDependencyCondition.START });
    }

    const albSg = new ec2.SecurityGroup(this, "AlbSg", { vpc, description: "BolBahi ALB" });
    const linkSg = new ec2.SecurityGroup(this, "VpcLinkSg", { vpc, description: "API Gateway VPC link" });
    if (props.useCloudFront) {
      albSg.addIngressRule(ec2.Peer.prefixList(cloudFrontPrefixList(this.region)), ec2.Port.tcp(80), "CloudFront origin-facing only");
    } else {
      albSg.addIngressRule(linkSg, ec2.Port.tcp(80), "API Gateway VPC link only");
    }
    const svcSg = new ec2.SecurityGroup(this, "SvcSg", { vpc, description: "BolBahi tasks" });
    svcSg.addIngressRule(albSg, ec2.Port.tcp(8000), "ALB to API");

    const service = new ecs.FargateService(this, "Service", { cluster, taskDefinition: task, desiredCount: 1,
      assignPublicIp: true, securityGroups: [svcSg], vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC },
      healthCheckGracePeriod: cdk.Duration.seconds(300), minHealthyPercent: 100, maxHealthyPercent: 200,
      circuitBreaker: { rollback: true }, serviceName: "bolbahi" });

    const alb = new elbv2.ApplicationLoadBalancer(this, "Alb", { vpc, internetFacing: props.useCloudFront, securityGroup: albSg,
      idleTimeout: cdk.Duration.seconds(300), dropInvalidHeaderFields: true,
      vpcSubnets: { subnetType: ec2.SubnetType.PUBLIC } });
    const listener = alb.addListener("Http", { port: 80, open: false });
    listener.addTargets("Api", { port: 8000, protocol: elbv2.ApplicationProtocol.HTTP,
      targets: [service.loadBalancerTarget({ containerName: "api", containerPort: 8000 })],
      healthCheck: { path: "/api/health", healthyHttpCodes: "200", interval: cdk.Duration.seconds(20) },
      deregistrationDelay: cdk.Duration.seconds(20) });

    // ---------------- public HTTPS entry (required for microphone access)
    let publicUrl: string;
    if (!props.useCloudFront) {
      // API Gateway HTTP API -> VPC link -> internal ALB. The container also serves the frontend.
      // HTTP APIs do not proxy WebSockets, so the browser uses per-utterance HTTPS upload.
      const link = new apigwv2.VpcLink(this, "VpcLink", { vpc, subnets: { subnetType: ec2.SubnetType.PUBLIC },
        securityGroups: [linkSg] });
      const integ = new apigwInt.HttpAlbIntegration("AlbIntegration", listener, { vpcLink: link,
        parameterMapping: new apigwv2.ParameterMapping().appendHeader("X-Origin-Verify",
          apigwv2.MappingValue.custom(props.originSecret)) });
      const http = new apigwv2.HttpApi(this, "HttpApi", { apiName: "bolbahi", defaultIntegration: integ,
        description: "BolBahi public HTTPS endpoint" });
      const stage = http.defaultStage!.node.defaultChild as apigwv2.CfnStage;
      stage.defaultRouteSettings = { throttlingBurstLimit: 200, throttlingRateLimit: 100 };
      publicUrl = http.apiEndpoint;
    } else {
      publicUrl = this.cloudFront(alb, props);
    }

    new cdk.CfnOutput(this, "Url", { value: publicUrl });
    this.background(table, key, props, alb);
    new cdk.CfnOutput(this, "TableName", { value: table.tableName });
  }

  private cloudFront(alb: elbv2.ApplicationLoadBalancer, props: AppProps): string {
    const site = new s3.Bucket(this, "Site", { blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED, enforceSSL: true,
      removalPolicy: cdk.RemovalPolicy.DESTROY, autoDeleteObjects: true });
    const spa = new cloudfront.Function(this, "SpaRewrite", { code: cloudfront.FunctionCode.fromInline(
      "function handler(e){var r=e.request;if(r.uri.indexOf('.')===-1){r.uri='/index.html';}return r;}") });
    const albOrigin = new origins.LoadBalancerV2Origin(alb, { protocolPolicy: cloudfront.OriginProtocolPolicy.HTTP_ONLY,
      customHeaders: { "X-Origin-Verify": props.originSecret }, readTimeout: cdk.Duration.seconds(60),
      keepaliveTimeout: cdk.Duration.seconds(60) });
    const apiBehavior: cloudfront.BehaviorOptions = { origin: albOrigin, allowedMethods: cloudfront.AllowedMethods.ALLOW_ALL,
      cachePolicy: cloudfront.CachePolicy.CACHING_DISABLED, viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
      originRequestPolicy: cloudfront.OriginRequestPolicy.ALL_VIEWER_EXCEPT_HOST_HEADER };
    const dist = new cloudfront.Distribution(this, "Cdn", {
      comment: "BolBahi", defaultRootObject: "index.html", priceClass: cloudfront.PriceClass.PRICE_CLASS_200,
      defaultBehavior: { origin: origins.S3BucketOrigin.withOriginAccessControl(site),
        viewerProtocolPolicy: cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
        cachePolicy: cloudfront.CachePolicy.CACHING_OPTIMIZED, compress: true,
        functionAssociations: [{ function: spa, eventType: cloudfront.FunctionEventType.VIEWER_REQUEST }],
        responseHeadersPolicy: cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS },
      additionalBehaviors: { "/api/*": apiBehavior, "/ws/*": apiBehavior },
    });
    new s3deploy.BucketDeployment(this, "DeploySite", {
      sources: [s3deploy.Source.asset(path.join(__dirname, "..", "..", "frontend", "dist"))],
      destinationBucket: site, distribution: dist, distributionPaths: ["/*"], memoryLimit: 512,
    });
    return `https://${dist.distributionDomainName}`;
  }

  private background(table: dynamodb.ITable, key: kms.IKey, props: AppProps, alb: elbv2.ApplicationLoadBalancer) {
    // ---------------- background: hourly audit-chain verification (Lambda + EventBridge)
    const verifier = new lambda.Function(this, "AuditVerifier", {
      runtime: lambda.Runtime.PYTHON_3_12, handler: "audit_verify.handler", timeout: cdk.Duration.seconds(60),
      code: lambda.Code.fromAsset(path.join(__dirname, "..", "lambda")), memorySize: 256,
      environment: { TABLE_NAME: table.tableName, GROUP_IDS: "durga-sitapur" },
      logRetention: logs.RetentionDays.ONE_MONTH,
    });
    table.grantReadData(verifier);
    verifier.addToRolePolicy(new iam.PolicyStatement({ actions: ["cloudwatch:PutMetricData"], resources: ["*"],
      conditions: { StringEquals: { "cloudwatch:namespace": "BolBahi" } } }));
    new events.Rule(this, "AuditSchedule", { schedule: events.Schedule.rate(cdk.Duration.hours(1)),
      targets: [new targets.LambdaFunction(verifier)] });

    // ---------------- monitoring, alerts, budget, CloudTrail
    const topic = new sns.Topic(this, "Alerts", { displayName: "BolBahi alerts" });
    topic.addSubscription(new subs.EmailSubscription(props.alertEmail));
    new cw.Alarm(this, "AuditChainBroken", {
      metric: new cw.Metric({ namespace: "BolBahi", metricName: "AuditChainValid", statistic: "Minimum",
        period: cdk.Duration.hours(1), dimensionsMap: { GroupId: "durga-sitapur" } }),
      threshold: 1, comparisonOperator: cw.ComparisonOperator.LESS_THAN_THRESHOLD, evaluationPeriods: 1,
      treatMissingData: cw.TreatMissingData.NOT_BREACHING, alarmDescription: "Audit hash chain failed verification",
    }).addAlarmAction(new cwActions.SnsAction(topic));
    new cw.Alarm(this, "Api5xx", {
      metric: alb.metrics.httpCodeTarget(elbv2.HttpCodeTarget.TARGET_5XX_COUNT, { period: cdk.Duration.minutes(5) }),
      threshold: 10, evaluationPeriods: 1, treatMissingData: cw.TreatMissingData.NOT_BREACHING,
    }).addAlarmAction(new cwActions.SnsAction(topic));

    new budgets.CfnBudget(this, "Budget", {
      budget: { budgetName: "bolbahi-monthly", budgetType: "COST", timeUnit: "MONTHLY",
        budgetLimit: { amount: props.monthlyBudgetUsd, unit: "USD" } },
      notificationsWithSubscribers: [50, 80, 100].map((pct) => ({
        notification: { notificationType: "ACTUAL", comparisonOperator: "GREATER_THAN", threshold: pct, thresholdType: "PERCENTAGE" },
        subscribers: [{ subscriptionType: "EMAIL", address: props.alertEmail }],
      })).concat([{
        notification: { notificationType: "FORECASTED", comparisonOperator: "GREATER_THAN", threshold: 100, thresholdType: "PERCENTAGE" },
        subscribers: [{ subscriptionType: "EMAIL", address: props.alertEmail }],
      }]),
    });

    const trailBucket = new s3.Bucket(this, "TrailBucket", { blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED, enforceSSL: true,
      lifecycleRules: [{ expiration: cdk.Duration.days(365) }], removalPolicy: cdk.RemovalPolicy.RETAIN });
    new cloudtrail.Trail(this, "Trail", { trailName: "bolbahi-trail", bucket: trailBucket,
      isMultiRegionTrail: true, includeGlobalServiceEvents: true, enableFileValidation: true });

  }
}

/** AWS-managed prefix list "com.amazonaws.global.cloudfront.origin-facing" (IDs are per region). */
function cloudFrontPrefixList(region: string): string {
  const ids: Record<string, string> = { "ap-south-1": "pl-9aa247f3" };
  const id = ids[region];
  if (!id) throw new Error(`add CloudFront prefix list id for ${region}`);
  return id;
}
