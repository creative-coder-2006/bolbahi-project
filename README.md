# BolBahi · बोलबही

**The financial operating system India's Self-Help Groups can speak to.**
*Speak your language. Manage your money. Verify every transaction.*

BolBahi is a multilingual, voice-first bookkeeping system for SHGs. A secretary runs the whole meeting by talking:
attendance, savings, loan repayments, loan requests, corrections, cash reconciliation and sealing the meeting.
A member calls in, enters her PIN, and hears her own balance in her own language. Built for the
Scaler × Wispr Flow *India Runs on Voice* competition.

**Live:** https://vbjwiej8ec.execute-api.ap-south-1.amazonaws.com · **Demo:** [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) · **Deployment notes:** [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)

## What makes it different

* **11 languages from the ground up:** Hindi, Indian English, Kannada, Telugu, Tamil, Bengali, Gujarati, Malayalam,
  Marathi, Odia, Punjabi. Each language is a JSON pack (financial lexicon, full 1–99 number grammar, Indian
  fractions like डेढ़/ढाई/साढ़े, response templates). Adding a language = adding a pack; the engine never changes.
* **One canonical financial engine.** ₹100 spoken in any of the 11 languages produces the *identical* ledger
  record (tested). Money is integer paise, never a float; interest is integer basis points.
* **The AI never touches the money.** Speech becomes a *proposal*; deterministic code validates it, reads it back
  in the user's language and waits for an explicit "yes" (voice or keypad) before a single atomic DynamoDB write.
  Amounts are parsed by a deterministic number grammar, and the LLM fallback (Bedrock, or a self-hosted open model) must reproduce a number that
  grammar actually heard ("amount guard").
* **Code-switching** ("Rekha ne hundred rupees savings mein jama kiye", "ಮೀನಾ ಎರಡು ಸಾವಿರ ರೂಪಾಯಿ loan ಕೇಳಿದ್ದಾರೆ") works
  because every pack's vocabulary is active at once and names are matched script-independently.
* **One language per call:** the caller picks her language before dialling and it stays fixed for the call, so
  recognition listens for exactly that language. A meeting can continue across calls in different languages.
* **Tamper-evident books:** every write appends a SHA-256 hash-chained audit event in the same transaction;
  corrections are reversals, never edits; meetings are sealed with a receipt; an hourly Lambda re-verifies the chain.
* **Honest capability matrix:** [`docs/LANGUAGE_CAPABILITY.md`](docs/LANGUAGE_CAPABILITY.md) is generated from
  test runs, including real speech through Amazon Transcribe for every language.

## Live-demo hardening
* **Mentor sandboxes:** every browser gets its own private copy of the demo group (`sbx-…`), so people testing at the
  same time never see each other's meetings or resets.
* **Text-first replies:** text in ~0.2 s; speech streamed sentence by sentence; common prompts pre-generated in all
  11 languages; translation never on the critical path.
* **Tolerant understanding:** colloquial verbs ("दिए", "ಕೊಟ್ಟರು", "gave"), fuzzy matching of recognition slips, and
  Transcribe custom vocabularies with member names.
* **Adaptive open mic:** noise-floor-tracking voice threshold with a visible level meter. See `docs/MIC_REHEARSAL.md`.

## Architecture

All runtime services run on AWS in **ap-south-1 (Mumbai)**. Details and diagrams: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

| Layer | Service |
|---|---|
| Frontend | React + TypeScript + Vite + Tailwind, Noto fonts for all 10 scripts (self-hosted); served by the API container behind API Gateway (S3 + CloudFront path ready once the account is verified for CloudFront) |
| Voice transport | HTTPS per-utterance upload via API Gateway HTTP API → VPC link → internal ALB → ECS Fargate (WebSocket streaming with live captions when served via CloudFront or locally) |
| Speech recognition | Amazon Transcribe Streaming, constrained language identification (≤ 5 candidates) |
| Understanding | Deterministic multilingual lexicon parser; guarded LLM fallback: Amazon Bedrock (Claude Haiku 4.5) when available, else self-hosted Qwen2.5-3B (llama.cpp sidecar) reading Amazon Translate's English |
| Speech output | Amazon Polly *Kajal* (hi-IN, en-IN) + self-hosted Meta MMS-TTS sidecar for the other 9 languages |
| Data | DynamoDB single table, KMS customer-managed key, PITR, idempotency keys |
| Background | EventBridge → Lambda audit-chain verifier → CloudWatch alarm → SNS |
| Governance | CloudTrail, Secrets Manager, AWS Budgets alerts, all resources tagged `Project=BolBahi` |
| IaC | AWS CDK (TypeScript): `infra/` |

## Repository

```
backend/            FastAPI app, financial engine, language packs, NLU, voice adapters, 193 tests
  app/lang/packs/   11 language packs (JSON)
  app/engine/       ledger.py: deterministic, language-neutral accounting + audit chain
  app/nlu/          intent.py (lexicon), bedrock.py + local_llm.py (guarded fallbacks)
  app/voice/        asr.py (Transcribe streaming), tts.py (Polly + Indic TTS)
  app/conversation.py  durable state machine (read-back → confirm → commit)
tts-service/        self-hosted Indic TTS (MMS-TTS, 9 languages) container
frontend/           phone-call simulator, federation dashboard, capability page
infra/              CDK: BolBahiBuild (ECR, builders) + BolBahiApp (everything else)
scripts/            spoken_e2e.py, capability_report.py, build_images.py
docs/               architecture, capability matrix, cost, demo script, limitations
```

## Run locally

```bash
python -m venv .venv && .venv/Scripts/pip install -r backend/requirements.txt pytest
cd backend && python -m pytest -q          # 193 tests, no AWS needed
LOCAL_AWS_PROFILE=bolbahi-dev uvicorn app.main:app --port 8000   # uses Transcribe/Polly; in-memory store
cd ../tts-service && uvicorn app:app --port 8001                 # optional: Indic voices
cd ../frontend && npm install && npm run dev                      # http://localhost:5173
```

## Deploy

```bash
cd infra && npm install
npx cdk deploy BolBahiBuild --profile bolbahi-dev --outputs-file outputs-build.json
python ../scripts/build_images.py --tag v1            # builds images inside AWS, pushes to ECR
(cd ../frontend && npm run build)
npx cdk deploy BolBahiApp --profile bolbahi-dev -c imageTag=v1
python ../scripts/spoken_e2e.py https://<cloudfront-domain> --out ../tmp/spoken_deployed.json
python ../scripts/capability_report.py ../tmp/spoken_deployed.json
```

## Fictional demo data

*Durga Mahila Samooh, Sitapur*: 5 members (Rekha, Geeta, Sunita, Meena, Lakshmi), PINs 1001–1005, opening cash
₹15,000, two running loans (Sunita, Lakshmi). All names, PINs and balances are invented.

## Limitations

See [`docs/KNOWN_LIMITATIONS.md`](docs/KNOWN_LIMITATIONS.md). In short: Bedrock is blocked on this account (a
self-hosted open model is the fallback instead), spoken tests use synthetic voices, the MMS voices are non-commercial,
Cognito is not yet in front of the dashboard, and dialects are not claimed.
