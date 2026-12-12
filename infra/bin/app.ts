#!/usr/bin/env node
import * as cdk from "aws-cdk-lib";
import * as fs from "fs";
import * as path from "path";
import * as crypto from "crypto";
import { BolBahiBuildStack } from "../lib/build-stack";
import { BolBahiAppStack } from "../lib/app-stack";

const app = new cdk.App();
const env = { account: process.env.CDK_DEFAULT_ACCOUNT, region: "ap-south-1" };
cdk.Tags.of(app).add("Project", "BolBahi");

// Origin-verify secret: generated once, kept locally (gitignored) and in Secrets Manager.
const secretFile = path.join(__dirname, "..", ".origin-secret");
if (!fs.existsSync(secretFile)) fs.writeFileSync(secretFile, crypto.randomBytes(24).toString("hex"));
const originSecret = fs.readFileSync(secretFile, "utf8").trim();

new BolBahiBuildStack(app, "BolBahiBuild", { env, description: "BolBahi container image build (ECR + CodeBuild)" });
new BolBahiAppStack(app, "BolBahiApp", {
  env, description: "BolBahi multilingual voice-first SHG financial OS",
  imageTag: app.node.tryGetContext("imageTag") || "latest",
  ttsImageTag: app.node.tryGetContext("ttsImageTag") || app.node.tryGetContext("imageTag") || "latest",
  llmImageTag: app.node.tryGetContext("llmImageTag"),
  originSecret,
  alertEmail: app.node.tryGetContext("alertEmail") || "bolbahi.project@gmail.com",
  monthlyBudgetUsd: Number(app.node.tryGetContext("budgetUsd") || 60),
  existingKeyArn: app.node.tryGetContext("existingKeyArn"),
  useCloudFront: app.node.tryGetContext("useCloudFront") === "true",
});
