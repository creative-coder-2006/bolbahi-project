# Five-minute real-microphone rehearsal (do this in Chrome before judging)

The in-app browser blocks microphones, so open-mic behaviour must be checked by a person, in the room
you will present in, with the laptop/mic you will use.

## Setup (1 min)
1. Open the live URL in **Chrome** (not the Claude app). Allow the microphone when asked.
2. Activity dashboard → note your **sandbox id** → **Reset demo data**.
3. Phone page → role **Bookkeeper / SHG Lead**, language **हिन्दी**, dial **999**, press the green button.

## What to watch on the phone display
* **Level bar + amber marker**: the bar is your mic level; the amber line is the voice threshold. The threshold
  re-learns the room's noise floor automatically between sentences. In silence the bar should stay **left** of the
  marker; when you speak it should jump **past** it and turn green.
* **Status**: *Listening…* → (you speak) → *Understanding…* → *Speaking* → *Listening…*.

## Checks (3 min)
| # | Do | Pass if |
|---|---|---|
| 1 | Stay silent 10 s | Nothing is sent (no new "Heard" line). |
| 2 | Say "बैठक शुरू करो" | One "Heard" line; meeting starts. |
| 3 | Say "रेखा ने सौ रुपये बचत जमा किए" at normal speed | Read-back appears instantly as text; voice starts within ~2–3 s. |
| 4 | Say "हाँ" | BolBahi asks you to press 1 or 0 (nothing recorded). |
| 5 | Press **1** | "Recorded" (instant, pre-generated audio). |
| 6 | Talk over BolBahi while it is speaking | Your speech is ignored (half-duplex); no echo loop. |
| 7 | Pause 2 s mid-sentence | It may cut there (end-of-speech = 1.1 s of silence). Then use **Push to talk** for long sentences. |
| 8 | Have someone chat at the next table | If it keeps triggering, press **Mute** between turns or switch to **Push to talk**. |

## If something is off
* **Never triggers** → mic input too quiet: raise the OS input volume; check Chrome's site permission.
* **Triggers on noise** → use Push to talk for the demo (hold the amber button while speaking).
* **Cuts long sentences** → speak in one breath, or Push to talk.
* **Wrong language heard** → check the language dropdown; recognition only listens for that language.
* Keypad 1/0, the **Type instead** keyboard icon, and **Speak for me** (synthetic voice through the real pipeline)
  always work as fallbacks.
