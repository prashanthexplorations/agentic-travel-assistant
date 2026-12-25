import os
import tempfile
import threading
import azure.cognitiveservices.speech as speechsdk
from langchain_core.messages import HumanMessage, SystemMessage
from core.llm_factory import get_llm  # match your project's existing LLM factory import


def transcribe_indian_audio(
    audio_bytes: bytes,
    candidate_locales: list[str] | None = None,
) -> tuple[str, str]:
    """Transcribe short WAV bytes with automatic Indian language detection.

    Uses continuous recognition so brief pauses mid-sentence do not truncate
    the transcript. Returns (transcript_text, detected_locale).
    """
    speech_key = os.getenv("AZURE_SPEECH_KEY", "")
    speech_region = os.getenv("AZURE_SPEECH_REGION", "eastus")
    if not speech_key:
        raise RuntimeError("AZURE_SPEECH_KEY is not configured.")

    locales = candidate_locales or ["en-IN", "hi-IN", "mr-IN", "te-IN"]

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        tmp.write(audio_bytes)
        tmp_path = tmp.name

    audio_config = None
    recognizer = None
    try:
        speech_config = speechsdk.SpeechConfig(
            subscription=speech_key,
            region=speech_region,
        )
        auto_detect = speechsdk.languageconfig.AutoDetectSourceLanguageConfig(
            languages=locales
        )
        audio_config = speechsdk.audio.AudioConfig(filename=tmp_path)
        recognizer = speechsdk.SpeechRecognizer(
            speech_config=speech_config,
            auto_detect_source_language_config=auto_detect,
            audio_config=audio_config,
        )

        done = threading.Event()
        chunks: list[str] = []
        detected_lang = locales[0]

        def on_recognized(evt):
            nonlocal detected_lang
            if evt.result.reason == speechsdk.ResultReason.RecognizedSpeech and evt.result.text:
                chunks.append(evt.result.text)
                lang_res = speechsdk.AutoDetectSourceLanguageResult(evt.result)
                if lang_res.language:
                    detected_lang = lang_res.language
            elif evt.result.reason == speechsdk.ResultReason.NoMatch:
                print(f"[SPEECH] NoMatch: {evt.result.no_match_details}")

        def on_canceled(evt):
            cancel = speechsdk.CancellationDetails(evt.result)
            if cancel.reason == speechsdk.CancellationReason.Error:
                print(f"[SPEECH] Canceled: reason={cancel.reason}, details={cancel.error_details}")
            done.set()

        def on_session_stopped(evt):
            done.set()

        recognizer.recognized.connect(on_recognized)
        recognizer.canceled.connect(on_canceled)
        recognizer.session_stopped.connect(on_session_stopped)

        recognizer.start_continuous_recognition_async().get()
        done.wait(timeout=30)
        recognizer.stop_continuous_recognition_async().get()

        transcript = " ".join(chunks).strip()
        if not transcript:
            return "", ""

        return transcript, detected_lang
    finally:
        # Release Windows file handles before removing the temp WAV
        del recognizer
        del audio_config
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass


def rephrase_spoken_prompt(transcript: str, detected_lang: str = "en-IN") -> str:
    """Clean up filler words and summarize a spoken transcript into a clear prompt."""
    if not transcript or len(transcript.strip()) < 5:
        return transcript.strip()

    try:
        llm = get_llm()
        resp = llm.invoke([
            SystemMessage(
                content=(
                    "You clean up voice-to-text transcripts for a Travel & Leisure Concierge. "
                    "Rewrite the user's spoken words into one clear, concise, grammatically correct "
                    "travel request in English (or preserve the user's intent if spoken in Hindi/Marathi/Telugu). "
                    "Remove filler words ('um', 'uh', 'and my', false starts), keep all cities, dates, "
                    "budgets, pax counts, and food preferences exact, and do NOT invent any details. "
                    "Return ONLY the rewritten request."
                )
            ),
            HumanMessage(content=f"Detected locale: {detected_lang}\nSpoken text: {transcript}"),
        ])
        cleaned = (resp.content or "").strip()
        return cleaned if cleaned else transcript.strip()
    except Exception:
        # Fail open to raw transcript so voice input never breaks
        return transcript.strip()