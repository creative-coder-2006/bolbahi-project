import * as cdk from "aws-cdk-lib";
import { Construct } from "constructs";
import * as ecr from "aws-cdk-lib/aws-ecr";
import * as codebuild from "aws-cdk-lib/aws-codebuild";
import * as s3assets from "aws-cdk-lib/aws-s3-assets";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as iam from "aws-cdk-lib/aws-iam";
import * as path from "path";

/** Container images are built inside AWS (CodeBuild) so the large speech-model image never
 *  has to be pushed from a developer laptop. Only source code is uploaded. */
export class BolBahiBuildStack extends cdk.Stack {
  public readonly backendRepo: ecr.Repository;
  public readonly ttsRepo: ecr.Repository;
  public readonly llmRepo: ecr.Repository;

  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);
    const lifecycle = [{ maxImageCount: 5, description: "keep last 5" }];
    this.backendRepo = new ecr.Repository(this, "BackendRepo", {
      repositoryName: "bolbahi-backend", imageScanOnPush: true, lifecycleRules: lifecycle,
      removalPolicy: cdk.RemovalPolicy.DESTROY, emptyOnDelete: true,
    });
    this.ttsRepo = new ecr.Repository(this, "TtsRepo", {
      repositoryName: "bolbahi-indic-tts", imageScanOnPush: true, lifecycleRules: lifecycle,
      removalPolicy: cdk.RemovalPolicy.DESTROY, emptyOnDelete: true,
    });
    // Self-hosted open-weight LLM (llama.cpp server + baked GGUF model), used when Bedrock is unavailable.
    this.llmRepo = new ecr.Repository(this, "LlmRepo", {
      repositoryName: "bolbahi-llm", imageScanOnPush: true, lifecycleRules: [{ maxImageCount: 2, description: "keep last 2" }],
      removalPolicy: cdk.RemovalPolicy.DESTROY, emptyOnDelete: true,
    });

    const source = new s3assets.Asset(this, "Source", {
      path: path.join(__dirname, "..", ".."),
      exclude: ["**/node_modules", "**/.venv*", "**/.git", "**/cdk.out", "**/dist", "**/tmp", "**/__pycache__",
        "frontend", "infra", "docs", "*.json", "!backend/**", "**/.pytest_cache", ".claude"],
    });

    const project = new codebuild.Project(this, "ImageBuild", {
      projectName: "bolbahi-image-build",
      source: codebuild.Source.s3({ bucket: source.bucket, path: source.s3ObjectKey }),
      environment: { buildImage: codebuild.LinuxBuildImage.STANDARD_7_0, privileged: true,
        computeType: codebuild.ComputeType.MEDIUM },
      timeout: cdk.Duration.minutes(45),
      environmentVariables: {
        BACKEND_REPO: { value: this.backendRepo.repositoryUri },
        TTS_REPO: { value: this.ttsRepo.repositoryUri },
        IMAGE_TAG: { value: "latest" },
        BUILD_TARGETS: { value: "backend,tts" },
      },
      buildSpec: codebuild.BuildSpec.fromObject({
        version: "0.2",
        phases: {
          pre_build: { commands: [
            "aws ecr get-login-password --region $AWS_REGION | docker login --username AWS --password-stdin $(echo $BACKEND_REPO | cut -d/ -f1)",
          ]},
          build: { commands: [
            'if echo "$BUILD_TARGETS" | grep -q backend; then docker build -t $BACKEND_REPO:$IMAGE_TAG backend && docker push $BACKEND_REPO:$IMAGE_TAG; fi',
            'if echo "$BUILD_TARGETS" | grep -q tts; then docker build -t $TTS_REPO:$IMAGE_TAG tts-service && docker push $TTS_REPO:$IMAGE_TAG; fi',
          ]},
        },
      }),
    });
    this.backendRepo.grantPullPush(project);
    this.ttsRepo.grantPullPush(project);

    // Fallback builder for accounts whose CodeBuild concurrency quota is 0 (new accounts):
    // a one-shot EC2 instance that builds, pushes and terminates itself (scripts/build_images.py).
    const logs = new s3.Bucket(this, "BuildLogs", { blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      encryption: s3.BucketEncryption.S3_MANAGED, enforceSSL: true, lifecycleRules: [{ expiration: cdk.Duration.days(14) }],
      removalPolicy: cdk.RemovalPolicy.DESTROY, autoDeleteObjects: true });
    const builderRole = new iam.Role(this, "BuilderRole", { assumedBy: new iam.ServicePrincipal("ec2.amazonaws.com"),
      description: "One-shot BolBahi image builder" });
    this.backendRepo.grantPullPush(builderRole);
    this.ttsRepo.grantPullPush(builderRole);
    this.llmRepo.grantPullPush(builderRole);
    source.grantRead(builderRole);
    logs.grantWrite(builderRole);
    const profile = new iam.CfnInstanceProfile(this, "BuilderProfile", { roles: [builderRole.roleName] });

    new cdk.CfnOutput(this, "BuilderProfileArn", { value: profile.attrArn });
    new cdk.CfnOutput(this, "BuildLogBucket", { value: logs.bucketName });
    new cdk.CfnOutput(this, "BackendRepoUri", { value: this.backendRepo.repositoryUri });
    new cdk.CfnOutput(this, "TtsRepoUri", { value: this.ttsRepo.repositoryUri });
    new cdk.CfnOutput(this, "LlmRepoUri", { value: this.llmRepo.repositoryUri });
    new cdk.CfnOutput(this, "BuildProject", { value: project.projectName });
    new cdk.CfnOutput(this, "SourceBucket", { value: source.s3BucketName });
    new cdk.CfnOutput(this, "SourceKey", { value: source.s3ObjectKey });
  }
}
