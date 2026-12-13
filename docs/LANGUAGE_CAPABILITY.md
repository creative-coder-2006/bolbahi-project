# Language capability matrix

Generated 2026-12-12T20:42:40Z by `scripts/capability_report.py` from real test runs. Nothing here is hand-edited.

* **Unit tests**: the 10 mandatory tests per language (greeting, meeting start, attendance, savings, repayment,
  amount correction, member balance, currency read-back, fixed call language (a 'speak in X' request changes nothing), invalid input).
* **Spoken E2E**: Input audio is synthetic speech (Amazon Polly for hi/en, self-hosted MMS-TTS for others), recognised by Amazon Transcribe Streaming with language identification. Source: `https://vbjwiej8ec.execute-api.ap-south-1.amazonaws.com`.
* **Status**: *fully tested* requires 10/10 unit tests **and** a spoken end-to-end pass.

| Language | Locale | ASR (Amazon Transcribe streaming) | NLU | Spoken output | Unit tests | Spoken E2E (synthetic voice → Transcribe → ledger) | What Transcribe heard | Status |
|---|---|---|---|---|---|---|---|---|
| हिन्दी (Hindi) | `hi-IN` | `hi-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Amazon Polly `Kajal` (neural) | 10/10 | ✅ pass | रेखा ने एक सौ रूपये बचत जमा किये। | **fully tested** |
| English | `en-IN` | `en-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Amazon Polly `Kajal` (neural) | 10/10 | ✅ pass | Rekha deposited ₹100 in savings. | **fully tested** |
| ಕನ್ನಡ (Kannada) | `kn-IN` | `kn-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-kan` | 10/10 | ✅ pass | ರೇಖಾ ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು, | **fully tested** |
| తెలుగు (Telugu) | `te-IN` | `te-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-tel` | 10/10 | ✅ pass | రేక వంద రూపాయలు పొదుపు జమ చేశారు. | **fully tested** |
| தமிழ் (Tamil) | `ta-IN` | `ta-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-tam` | 10/10 | ✅ pass | வேக ₹100 சேமிப்பாகச் செலுத்தினார். | **fully tested** |
| বাংলা (Bengali) | `bn-IN` | `bn-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-ben` | 10/10 | ✅ pass | রেখা ৳100 সঞ্চয় জমা দিয়েছেন। | **fully tested** |
| ગુજરાતી (Gujarati) | `gu-IN` | `gu-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-guj` | 10/10 | ❌ fail | તે ખાય સો રૂપિયા બચત જમા કરાવી | **partially tested** |
| മലയാളം (Malayalam) | `ml-IN` | `ml-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-mal` | 10/10 | ✅ pass | ഏക നൂറ് രൂപ സമ്പാദ്യമായി നിക്ഷേപിച്ചു | **fully tested** |
| मराठी (Marathi) | `mr-IN` | `mr-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-mar` | 10/10 | ✅ pass | रेखाने शंभर रुपये बचत जमा केली. | **fully tested** |
| ଓଡ଼ିଆ (Odia) | `or-IN` | `or-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-ory` | 10/10 | ✅ pass | ରେଖା ଏକ ଶହେ ଟଙ୍କା ସଞ୍ଚୟ ଜମା କଲେ। | **fully tested** |
| ਪੰਜਾਬੀ (Punjabi) | `pa-IN` | `pa-IN`, LID-capable | lexicon + number grammar; Bedrock fallback | Self-hosted `facebook/mms-tts-pan` | 10/10 | ✅ pass | ਠੇਖਾ ਨੇ ਸੌ ਰੁਪਏ ਬੱਚਤ ਜਮ੍ਹ ਨਾ ਕੀਤੇ | **fully tested** |

## Per-layer notes

| Layer | Provider | Coverage |
|---|---|---|
| Speech recognition | Amazon Transcribe Streaming, `ap-south-1` | All 11 locales support streaming in ap-south-1 (verified against the AWS supported-languages table). Language identification uses at most 5 candidates (session, group, member preference). Short expected answers (yes/no, cash figure, PIN) lock recognition to the session language. |
| Language understanding | BolBahi lexicon parser (11 JSON language packs) | Keywords, romanised and English aliases, full 1–99 number tables, hundreds/thousands/lakh/crore, Indian fractions (डेढ़, ढाई, साढ़े, सवा, पौने…). Script-independent member-name matching. |
| LLM fallback | Amazon Bedrock `in.anthropic.claude-haiku-4-5` | Wired with tool-use structured output, amount guard and identity guard. **Currently blocked at account level** ("Operation not allowed"), so production runs deterministic-only. |
| Speech output | Amazon Polly `Kajal` (neural) for hi-IN and en-IN; self-hosted Meta MMS-TTS (VITS) on ECS Fargate for the other 9 | Polly has no Kannada/Telugu/Tamil/Bengali/Gujarati/Malayalam/Marathi/Odia/Punjabi voice (verified with DescribeVoices). MMS-TTS models are CC-BY-NC-4.0: fine for this competition demo, **not for commercial use**. Indic Parler-TTS (Apache-2.0) on a GPU task is the documented commercial path. |
| Dialects | none claimed | Bhojpuri/Awadhi/Bundeli and regional Kannada/Telugu/Tamil variants use the closest supported locale plus vocabulary; accuracy is **not** validated. Low confidence triggers clarification. |
