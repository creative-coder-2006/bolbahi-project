"""Builds the language capability matrix from real test evidence.

Inputs : pytest results (10 mandatory tests per language) + a spoken E2E results file.
Outputs: backend/app/capability_results.json (served by /api/languages)
         docs/LANGUAGE_CAPABILITY.md

Status rules (no language is called "fully tested" without an end-to-end spoken pass):
  fully tested      10/10 unit tests AND spoken E2E pass (speech -> Transcribe -> ledger)
  partially tested  10/10 unit tests, spoken E2E failed or not run
  degraded          any unit test failing
"""
import json
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
from app.lang import registry  # noqa: E402

args = [a for a in sys.argv[1:] if not a.startswith("--")]
PUBLISH = "--publish" in sys.argv
spoken_file = Path(args[0]) if args else ROOT / "tmp" / "spoken_deployed.json"
junit = ROOT / "tmp" / "junit.xml"
subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={junit}",
                "tests/test_languages.py"], cwd=BACKEND, check=False)
per = {l: {"unit_total": 0, "unit_passed": 0, "failed": []} for l in registry.LOCALES}
for tc in ET.parse(junit).getroot().iter("testcase"):
    name = tc.get("name", "")
    if "[" not in name:
        continue
    loc = name.split("[")[1].rstrip("]")
    if loc not in per:
        continue
    per[loc]["unit_total"] += 1
    if tc.find("failure") is None and tc.find("error") is None:
        per[loc]["unit_passed"] += 1
    else:
        per[loc]["failed"].append(name.split("[")[0])

spoken = json.loads(spoken_file.read_text(encoding="utf-8")) if spoken_file.exists() else {}
out = {}
for p in registry.all_packs():
    l = p.locale
    s = spoken.get(l, {})
    step = (s.get("steps") or {}).get("saving", {})
    unit_ok = per[l]["unit_total"] == 10 and per[l]["unit_passed"] == 10
    e2e = s.get("e2e_pass") if s else None
    status = "fully tested" if unit_ok and e2e else "partially tested" if unit_ok else "degraded"
    out[l] = {**per[l], "spoken_e2e": e2e, "heard": step.get("heard"), "detected": step.get("detected"),
              "reply_audio": step.get("reply_audio"), "tts": p.tts, "asr": p.asr, "status": status}
out["_meta"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "note": (spoken.get("_meta") or {}).get("note", "spoken E2E not run"),
                "spoken_source": (spoken.get("_meta") or {}).get("base")}
(BACKEND / "app" / "capability_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

rows = ["| Language | Locale | ASR (Amazon Transcribe streaming) | NLU | Spoken output | Unit tests | Spoken E2E (synthetic voice → Transcribe → ledger) | What Transcribe heard | Status |",
        "|---|---|---|---|---|---|---|---|---|"]
for p in registry.all_packs():
    r = out[p.locale]
    tts = f"Amazon Polly `{p.tts['voice']}` ({p.tts['engine']})" if p.tts["provider"] == "amazon-polly" else f"Self-hosted `{p.tts['model']}`"
    e2e = "✅ pass" if r["spoken_e2e"] else ("❌ fail" if r["spoken_e2e"] is False else "not run")
    rows.append(f"| {p.native_name}" + ("" if p.native_name == p.english_name.split(" ")[0] else f" ({p.english_name})") + " |"
                f" `{p.locale}` | `{p.asr['code']}`, LID-capable | lexicon + number grammar; Bedrock fallback | {tts} | "
                f"{r['unit_passed']}/{r['unit_total']} | {e2e} | {r['heard'] or '—'} | **{r['status']}** |")
md = f"""# Language capability matrix

Generated {out['_meta']['at']} by `scripts/capability_report.py` from real test runs. Nothing here is hand-edited.

* **Unit tests**: the 10 mandatory tests per language (greeting, meeting start, attendance, savings, repayment,
  amount correction, member balance, currency read-back, fixed call language (a 'speak in X' request changes nothing), invalid input).
* **Spoken E2E**: {out['_meta']['note']} Source: `{out['_meta']['spoken_source']}`.
* **Status**: *fully tested* requires 10/10 unit tests **and** a spoken end-to-end pass.

{chr(10).join(rows)}

## Per-layer notes

| Layer | Provider | Coverage |
|---|---|---|
| Speech recognition | Amazon Transcribe Streaming, `ap-south-1` | All 11 locales support streaming in ap-south-1 (verified against the AWS supported-languages table). Language identification uses at most 5 candidates (session, group, member preference). Short expected answers (yes/no, cash figure, PIN) lock recognition to the session language. |
| Language understanding | BolBahi lexicon parser (11 JSON language packs) | Keywords, romanised and English aliases, full 1–99 number tables, hundreds/thousands/lakh/crore, Indian fractions (डेढ़, ढाई, साढ़े, सवा, पौने…). Script-independent member-name matching. |
| LLM fallback | Amazon Bedrock `in.anthropic.claude-haiku-4-5` | Wired with tool-use structured output, amount guard and identity guard. **Currently blocked at account level** ("Operation not allowed"), so production runs deterministic-only. |
| Speech output | Amazon Polly `Kajal` (neural) for hi-IN and en-IN; self-hosted Meta MMS-TTS (VITS) on ECS Fargate for the other 9 | Polly has no Kannada/Telugu/Tamil/Bengali/Gujarati/Malayalam/Marathi/Odia/Punjabi voice (verified with DescribeVoices). MMS-TTS models are CC-BY-NC-4.0: fine for this competition demo, **not for commercial use**. Indic Parler-TTS (Apache-2.0) on a GPU task is the documented commercial path. |
| Dialects | none claimed | Bhojpuri/Awadhi/Bundeli and regional Kannada/Telugu/Tamil variants use the closest supported locale plus vocabulary; accuracy is **not** validated. Low confidence triggers clarification. |
"""
(ROOT / "docs" / "LANGUAGE_CAPABILITY.md").write_text(md, encoding="utf-8")
if PUBLISH:  # make the live /languages page reflect this run without an image rebuild
    import boto3
    boto3.Session(profile_name="bolbahi-dev", region_name="ap-south-1").resource("dynamodb").Table("bolbahi").put_item(
        Item={"PK": "META", "SK": "CAPABILITY", "data": json.dumps(out, ensure_ascii=False)})
    print("published to DynamoDB META/CAPABILITY")
print(json.dumps({l: out[l]["status"] for l in registry.LOCALES}, ensure_ascii=False))
