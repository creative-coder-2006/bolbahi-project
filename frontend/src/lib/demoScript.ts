import type { Locale } from "./i18n";

export type Line = { text: string; locale: Locale; note: string };
export type Scene = { title: string; mode: "meeting" | "member"; lines: Line[] };

// The live demo. The call language is chosen before dialling and stays fixed for the whole call;
// every write is confirmed on the keypad (1 = yes, 0 = no). Pick another language before calling
// to run the same meeting in it.
export const SCENES: Scene[] = [
  { title: "1 · Start + attendance", mode: "meeting", lines: [
    { text: "बैठक शुरू करो, सुनीता आज नहीं आई", locale: "hi-IN", note: "Read-back of 4 of 5 present → keypad 1" },
  ]},
  { title: "2 · Savings", mode: "meeting", lines: [
    { text: "रेखा ने सौ रुपये बचत जमा किए", locale: "hi-IN", note: "Read-back → keypad 1 → DynamoDB" },
    { text: "बाकी सबने सौ-सौ जमा किए, गीता ने पचास", locale: "hi-IN", note: "Bulk: one entry per present member → keypad 1" },
  ]},
  { title: "3 · Loan repayment", mode: "meeting", lines: [
    { text: "लक्ष्मी ने हज़ार रुपये किस्त दी", locale: "hi-IN", note: "Interest + principal split by code → keypad 1" },
  ]},
  { title: "4 · Cash count + close", mode: "meeting", lines: [
    { text: "नकद गिनती", locale: "hi-IN", note: "Asks for the counted cash" },
    { text: "पंद्रह हज़ार रुपये", locale: "hi-IN", note: "Wrong count → recount requested" },
    { text: "सोलह हज़ार तीन सौ पचास रुपये", locale: "hi-IN", note: "Correct count → matched" },
    { text: "बैठक बंद करो", locale: "hi-IN", note: "Summary → seal → keypad 1" },
  ]},
  { title: "5 · Rekha checks her money (member, PIN 1001)", mode: "member", lines: [
    { text: "मेरी बचत कितनी है", locale: "hi-IN", note: "Her own savings only" },
    { text: "और मेरा कर्ज़?", locale: "hi-IN", note: "Her loan" },
  ]},
  { title: "Extra · Hinglish", mode: "meeting", lines: [
    { text: "Rekha ne hundred rupees savings mein jama kiye", locale: "hi-IN", note: "Code-switching inside one sentence" },
  ]},
];
