import type { Locale } from "./i18n";

export type Line = { text: string; locale: Locale; note: string };
export type Scene = { title: string; mode: "meeting" | "member"; lines: Line[] };

// The 3-minute competition demo (PRD part 16). Every line can be spoken live, or sent
// through the real Transcribe pipeline with a clearly labelled synthetic voice.
export const SCENES: Scene[] = [
  { title: "1 · Hindi meeting", mode: "meeting", lines: [
    { text: "बैठक शुरू करो, सुनीता आज नहीं आई", locale: "hi-IN", note: "Start meeting + attendance read-back → keypad 1" },
  ]},
  { title: "2 · Rekha saves ₹100 (Hindi)", mode: "meeting", lines: [
    { text: "रेखा ने सौ रुपये बचत जमा किए", locale: "hi-IN", note: "Extraction → read-back" },
    { text: "हाँ, सही है", locale: "hi-IN", note: "Explicit confirmation → DynamoDB" },
  ]},
  { title: "3 · Switch to Kannada mid-meeting", mode: "meeting", lines: [
    { text: "ಈಗ ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡಿ", locale: "kn-IN", note: "Language switch; meeting stays open" },
    { text: "ಮೀನಾ ಇನ್ನೂರು ರೂಪಾಯಿ ಉಳಿತಾಯ ಜಮಾ ಮಾಡಿದರು", locale: "kn-IN", note: "Same engine, Kannada input" },
    { text: "ಹೌದು, ಸರಿ", locale: "kn-IN", note: "Confirm in Kannada" },
    { text: "ಸುನೀತಾ ಸಾವಿರ ರೂಪಾಯಿ ಕಂತು ಕಟ್ಟಿದ್ದಾರೆ", locale: "kn-IN", note: "Repayment: interest + principal" },
    { text: "ಹೌದು, ಸರಿ", locale: "kn-IN", note: "Confirm" },
  ]},
  { title: "4 · Cash reconciliation (Kannada)", mode: "meeting", lines: [
    { text: "ಪೆಟ್ಟಿಗೆಯ ನಗದು ಎಣಿಕೆ ಮಾಡಿ", locale: "kn-IN", note: "Ask for the count" },
    { text: "ಹದಿನೈದು ಸಾವಿರ ರೂಪಾಯಿ", locale: "kn-IN", note: "Wrong count → recount requested" },
    { text: "ಹದಿನಾರು ಸಾವಿರದ ಮುನ್ನೂರು ರೂಪಾಯಿ", locale: "kn-IN", note: "Correct count → matched" },
  ]},
  { title: "5 · Rekha checks her balance (Telugu)", mode: "member", lines: [
    { text: "తెలుగులో మాట్లాడండి", locale: "te-IN", note: "PIN 1001 on keypad first" },
    { text: "నా పొదుపు ఎంత ఉంది", locale: "te-IN", note: "Her own balance only" },
  ]},
  { title: "Extra · Code-switching & bulk", mode: "meeting", lines: [
    { text: "बाकी सबने सौ-सौ जमा किए, गीता ने पचास", locale: "hi-IN", note: "Bulk: one record per member" },
    { text: "Rekha ne hundred rupees savings mein jama kiye", locale: "hi-IN", note: "Hinglish" },
    { text: "ಮೀನಾ ಎರಡು ಸಾವಿರ ರೂಪಾಯಿ loan ಕೇಳಿದ್ದಾರೆ", locale: "kn-IN", note: "Kannada + English loan request" },
    { text: "बैठक बंद करो", locale: "hi-IN", note: "Summary → seal → receipt" },
  ]},
];
