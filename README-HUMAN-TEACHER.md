# Adaptive Tutor

The tutor uses a 2D illustrated teacher beside a visual lesson board. The character reacts to speech and lesson state with mouth movement, blinking, gaze, and pointing/explaining poses. No 3D classroom or avatar is loaded in the active app.

## Run locally

```powershell
npm install
npm run dev
```

No backend or `.env` file is needed. Browser text-to-speech and voice recognition depend on browser/OS support. PDF text extraction, passage selection, lesson responses, diagrams, and quiz feedback run locally; document text and questions are not sent to an AI provider.

## Teaching experience

- The sample neural-network lessons reveal a canvas diagram in three spoken steps, with start, pause/resume, stop, repeat, and next-step controls.
- The illustrated assistant reacts to speaking, listening, thinking, paused, and pointing/explaining states. Speech-boundary events drive approximate word-timed mouth shapes; this is not phoneme-accurate lip-sync.
- Lesson diagrams are drawn in 2D on the board canvas. The sample lessons contain authored, deterministic explanations and diagrams; this is not generative AI.
- PDF page rendering and text extraction run in the browser. Rule-based analysis identifies simple headings, definitions, numbered steps, formulas, examples, and frequent terms, then selects passages using transparent word matching. Teaching a PDF explanation shows the cited passage and page-specific extracted terms on a source board; the original PDF page remains selectable. Scanned/image-only pages cannot be read, and PDF diagrams are displayed but not interpreted.
- PDF questions receive deterministic, extractive teaching templates and typed quizzes. Quiz scoring compares answer keywords against source text and is approximate.
- Quiz attempts, concepts studied, hint usage, and lesson/step position are stored in browser local storage. The progress panel reports observed history, not a mastery prediction.

## Avatar assets and limitations

GLB teacher files remain in `public/models` as staged/legacy assets, but the active interface does not load them. This avoids dependence on 3D rigs and authored animation clips. The current 2D illustration is a stylized assistant, not a photoreal person. Voice quality and speech boundary timing vary by browser.

There is no hosted AI inference, API key, OCR, image understanding, generative lesson authoring, evaluated mastery model, user account, or hosted avatar/voice service.

## Validation

```powershell
npm test
npm run build
```
