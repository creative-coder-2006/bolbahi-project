# Three-minute demonstration script

Before you start: open the dashboard → **Reset demo data**. On the phone page choose **Guided demo**,
accept the consent notice, press **Call**. Every line below can be spoken into the microphone, or sent with
**Speak for me**, which synthesises the line and streams it through the *real* Amazon Transcribe pipeline
(labelled as a synthetic voice). Keypad `1` = yes, `2` = no at any confirmation.

| # | Time | Say (language) | What the jury sees |
|---|---|---|---|
| 1 | 0:00 | **बैठक शुरू करो, सुनीता आज नहीं आई** (Hindi) | Meeting opens in DynamoDB, 11 of 12 present, Sunita absent. Hindi reply by Polly *Kajal*. |
| 2 | 0:20 | **रेखा ने सौ रुपये बचत जमा किए** | Live transcript, "Detected: Hindi", pipeline chips light up INTENT → VALIDATING → READ BACK → AWAITING CONFIRMATION. Confirmation card: Rekha ₹100. Nothing is written yet. |
|   | 0:35 | **हाँ, सही है** | COMMITTED card with the transaction id and audit hash. |
| 3 | 0:45 | **ಈಗ ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡಿ** (Kannada) | Language badge switches to ಕನ್ನಡ; the meeting is still open. |
|   | 0:55 | **ಮೀನಾ ಇನ್ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು** → **ಹೌದು, ಸರಿ** | Same engine, Kannada words → ₹200. Reply spoken by the self-hosted Kannada voice. |
|   | 1:15 | **ಸುನೀತಾ ಸಾವಿರ ರೂಪಾಯಿ ಕಂತು ಕಟ್ಟಿದ್ದಾರೆ** → **ಹೌದು, ಸರಿ** | Deterministic split: ₹120 interest (2 % of ₹6,000) + ₹880 principal, loan left ₹5,120. |
| 4 | 1:35 | **ಪೆಟ್ಟಿಗೆಯ ನಗದು ಎಣಿಕೆ ಮಾಡಿ** → **ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ** | Expected ₹16,300, counted ₹15,000 → difference ₹1,300, **recount requested** in Kannada. Ledger untouched. |
|   | 1:55 | **ಹದಿನಾರು ಸಾವಿರದ ಮುನ್ನೂರು ರೂಪಾಯಿ** | Reconciliation **matched**. |
| 5 | 2:10 | End call → mode **My account** → Call → keypad **1001** → **తెలుగులో మాట్లాడండి** → **నా పొదుపు ఎంత ఉంది** | Rekha logs in with her PIN, switches to Telugu, hears her own balance (₹2,500 savings) in Telugu. Asking for someone else's balance is refused. |
| 6 | 2:35 | Dashboard (switch UI language to ಕನ್ನಡ or తెలుగు) | Transactions with language badges (हिन्दी, ಕನ್ನಡ), member balances, reconciliation status, **Verify hash chain → Chain intact**, CSV export. |

Optional extras: bulk savings **बाकी सबने सौ-सौ जमा किए, गीता ने पचास** (one record per present member who hasn't saved,
Geeta ₹50); Hinglish **Rekha ne hundred rupees savings mein jama kiye**; Kannada + English **ಮೀನಾ ಎರಡು ಸಾವಿರ ರೂಪಾಯಿ loan ಕೇಳಿದ್ದಾರೆ**;
close **बैठक बंद करो** → spoken summary → **हाँ** → sealed with an 8-digit receipt.

Fallbacks during the live demo: keypad (1 yes / 2 no / 3 fix amount / 4 fix member), **Type instead**, and a refresh
of the page resumes the same call and pending transaction.
