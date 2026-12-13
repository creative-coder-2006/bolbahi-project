# Three-minute demonstration script

Before you start: Activity dashboard → **Reset demo data**. On the phone page pick the role
**Bookkeeper / SHG Lead** and the language **हिन्दी**, accept the consent notice, dial **999**, press the green
button and key the bookkeeper PIN **12345** (fictional; shown on the demo-PIN card). Only then does BolBahi name the group
and open the meeting line; before the PIN nothing is spoken about the group or recorded.
The microphone is open (BolBahi listens automatically after it finishes speaking; use Mute or Push-to-talk in a
loud room). Every line can also be sent with **Speak for me** (a labelled synthetic voice through the real Amazon
Transcribe pipeline).

**Confirmations are keypad-only: `1` = yes, `0` = no.** A spoken "yes" is refused on purpose ("please press 1 or 0"),
and the read-back repeats after 10 s without a keypress. `0` records nothing and asks you to say the entry again.
Language is chosen with the dropdown **before dialling** and stays fixed for the whole call (the picker is locked while a
call is live); recognition listens only for that language. To use another language, cut the call, pick it and dial again.

| # | Time | Say (language) | What the jury sees |
|---|---|---|---|
| 1 | 0:00 | **बैठक शुरू करो, सुनीता आज नहीं आई** (Hindi) → **keypad 1** | Meeting opens. Attendance is never assumed: BolBahi reads back "4 of 5 present, absent: Sunita" and waits for keypad 1. (Just "बैठक शुरू करो" makes it ask "who is absent today?") |
| 2 | 0:20 | **रेखा ने सौ रुपये बचत जमा किए** | Live transcript, "Detected: Hindi", pipeline chips light up INTENT → VALIDATING → READ BACK → AWAITING CONFIRMATION. Confirmation card: Rekha ₹100. Nothing is written yet. |
|   | 0:35 | **keypad 1** | COMMITTED card with the transaction id and audit hash. |
| 3 | 0:45 | Cut the call → language **ಕನ್ನಡ** → dial 999 again → PIN **12345** | A new Kannada call continues the same open meeting. |
|   | 0:55 | **ಮೀನಾ ಇನ್ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು** → **keypad 1** | Same engine, Kannada words → ₹200. Reply spoken by the self-hosted Kannada voice. |
|   | 1:15 | **ಸುನೀತಾ ಸಾವಿರ ರೂಪಾಯಿ ಕಂತು ಕಟ್ಟಿದ್ದಾರೆ** → **keypad 1** | Deterministic split: ₹120 interest (2 % of ₹6,000) + ₹880 principal, loan left ₹5,120. |
| 4 | 1:35 | **ಪೆಟ್ಟಿಗೆಯ ನಗದು ಎಣಿಕೆ ಮಾಡಿ** → **ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ** | Expected ₹16,300, counted ₹15,000 → difference ₹1,300, **recount requested** in Kannada. Ledger untouched. |
|   | 1:55 | **ಹದಿನಾರು ಸಾವಿರದ ಮುನ್ನೂರು ರೂಪಾಯಿ** | Reconciliation **matched**. |
| 5 | 2:10 | Cut the call → role **A member of the SHG**, language **తెలుగు** → dial 999 → PIN **1001** → **నా పొదుపు ఎంత ఉంది** (or keypad **2** savings, **3** loan, **4** last entries) | Rekha logs in with her PIN and hears her own balance (₹2,500 savings) in Telugu. Asking for someone else's balance is refused. |
| 6 | 2:35 | Dashboard (switch UI language to ಕನ್ನಡ or తెలుగు) | Transactions with language badges (हिन्दी, ಕನ್ನಡ), member balances, reconciliation status, **Verify hash chain → Chain intact**, CSV export. |

Optional extras: bulk savings **बाकी सबने सौ-सौ जमा किए, गीता ने पचास** (one record per present member who hasn't saved,
Geeta ₹50); Hinglish **Rekha ne hundred rupees savings mein jama kiye**; Kannada + English **ಮೀನಾ ಎರಡು ಸಾವಿರ ರೂಪಾಯಿ loan ಕೇಳಿದ್ದಾರೆ**;
close **बैठक बंद करो** → spoken summary → **keypad 1** → sealed with an 8-digit receipt.

Fallbacks during the live demo: keypad (1 yes / 0 no), **Type instead**, and a refresh
of the page resumes the same call and pending transaction.
