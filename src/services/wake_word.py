import json
from vosk import Model, KaldiRecognizer
import wave
import os
from pydub import AudioSegment

EN_MODEL = None
ZH_MODEL = None


def _load_models():
    """Load the large speech models only when wake-word detection is used."""
    global EN_MODEL, ZH_MODEL
    if EN_MODEL is None:
        EN_MODEL = Model("models/vosk-model-small-en-us-0.15")
    if ZH_MODEL is None:
        ZH_MODEL = Model("models/vosk-model-small-cn-0.22")
    return EN_MODEL, ZH_MODEL

WAKE_WORDS = {
    "en": ["mush", "mesh", "much", "marsh"],
    "zh": ["菇菇", "gugu", "gu gu", "姑姑", "咕咕", "无辜", "Google", "kuku", "goo goo", "哥哥", "刚刚"],
}


def detect_wake_word(wav_path: str) -> str | None:
    """Return 'en', 'zh', or None"""
    if not os.path.exists(wav_path):
        print(f"[WAKE] File not found: {wav_path}")
        return None
    
    try:
        en_model, zh_model = _load_models()
        # Check file size first
        file_size = os.path.getsize(wav_path)
        print(f"[WAKE] File size: {file_size} bytes")
        
        if file_size < 100:
            print(f"[WAKE] File too small, likely empty or just header")
            return None
        
        # Load audio and convert to mono if needed
        audio = AudioSegment.from_wav(wav_path)
        print(f"[WAKE] Original: {audio.channels}ch, {audio.frame_rate}Hz, {len(audio)}ms, {audio.sample_width}B")
        
        # Check if audio has actual content
        if len(audio) == 0:
            print(f"[WAKE] Audio segment is empty (0ms)")
            return None
        
        # Convert stereo to mono
        if audio.channels > 1:
            audio = audio.set_channels(1)
            print(f"[WAKE] Converted to mono")
        
        # Export as mono WAV for vosk
        mono_path = wav_path.replace(".wav", "_mono.wav")
        audio.export(mono_path, format="wav")
        
        # Process with vosk
        with wave.open(mono_path, "rb") as wf:
            framerate = wf.getframerate()
            n_frames = wf.getnframes()
            data = wf.readframes(n_frames)
            
            print(f"[WAKE] Mono file: {framerate}Hz, {n_frames} frames, {len(data)} bytes")
            
            if len(data) == 0:
                print("[WAKE] No audio data in mono file")
                os.remove(mono_path)
                return None
            
            # Create recognizers and process
            rec_en = KaldiRecognizer(en_model, framerate)
            rec_en.AcceptWaveform(data)
            result_en = rec_en.FinalResult()
            text_en = json.loads(result_en).get("text", "").lower()
            
            rec_zh = KaldiRecognizer(zh_model, framerate)
            rec_zh.AcceptWaveform(data)
            result_zh = rec_zh.FinalResult()
            text_zh = json.loads(result_zh).get("text", "").lower()
            
            print(f"[WAKE] EN: '{text_en}'")
            print(f"[WAKE] ZH: '{text_zh}'")
        
        # Clean up mono file
        os.remove(mono_path)
        
        # Check for wake words with fuzzy matching
        for w in WAKE_WORDS["en"]:
            if w.lower() in text_en:
                print(f"[WAKE] Detected EN wake word: {w}")
                return "en"
        
        for w in WAKE_WORDS["zh"]:
            if w.lower() in text_zh:
                print(f"[WAKE] Detected ZH wake word: {w}")
                return "zh"
        
        # Fuzzy check: if text contains 'gu' repeated or similar sounds
        if "gu" in text_zh or "ku" in text_zh or "goo" in text_zh:
            print(f"[WAKE] Fuzzy match for Chinese wake word")
            return "zh"
        
        return None
            
    except Exception as e:
        print(f"[WAKE] Error processing {wav_path}: {e}")
        return None
