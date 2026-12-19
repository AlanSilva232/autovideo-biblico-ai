from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from src.visual_shots import clamp_shots_per_scene

try:
    from dotenv import load_dotenv
except ModuleNotFoundError:  # permite importar/testar a config sem dependências instaladas
    def load_dotenv(*args, **kwargs):  # type: ignore[no-redef]
        return False


DEFAULT_VISUAL_CASCADE = ["fooocus", "cloudflare", "pollinations", "google", "huggingface"]


@dataclass
class AppConfig:
    # LLM (roteiro / história bíblica)
    llm_provider: str
    gemini_api_key: str
    gemini_model: str
    groq_api_key: str
    groq_model: str

    # Visuais (cascata automática de IAs gratuitas de alta qualidade)
    visual_provider: str
    visual_provider_order: list[str]
    visual_style: str

    # Fooocus-API (Google Colab T4 grátis ou servidor local)
    fooocus_api_url: str
    fooocus_performance: str

    # Google AI (Gemini Image / Imagen — usa GEMINI_API_KEY)
    google_image_model: str

    # Cloudflare Workers AI (FLUX.1-schnell grátis — 10.000 neurons/dia)
    cloudflare_account_id: str
    cloudflare_api_token: str
    cloudflare_image_model: str

    # Hugging Face Inference Router
    huggingface_api_key: str
    huggingface_image_model: str

    # Pexels & Pollinations
    pexels_api_key: str
    pollinations_model: str
    pollinations_api_key: str

    # Voz (Edge-TTS — cadência solene para narração bíblica)
    tts_voice: str
    tts_rate: str
    tts_pitch: str
    scene_pause_seconds: float

    # Trilha sonora de fundo
    music_enabled: bool
    music_volume: float
    music_dir: Path

    # Identidade do canal (marca d'água discreta + assinatura no final)
    channel_name: str
    channel_handle: str

    # Vídeo e legendas
    video_width: int
    video_height: int
    video_fps: int
    target_duration_seconds: int
    caption_words_per_chunk: int
    caption_highlight_color: str
    caption_text_color: str
    caption_stroke_color: str
    caption_font_size: int
    output_dir: Path
    visual_shots_per_scene: int = 2
    character_consistency: bool = True
    fooocus_character_mode: str = "faceswap_ip"  # faceswap_ip | ip_only | off
    # Multi-Nicho / Perfil ativo (padrão mantém compatibilidade 100% com o canal bíblico)
    profile_id: str = "biblico"
    language: str = "pt-BR"
    niche_key: str = "biblico"
    niche_description: str = ""
    tone_instructions: str = ""
    music_mood: str = "celestial"
    show_top_badge: bool = True
    show_watermark: bool = False
    default_hashtags: list[str] = field(default_factory=lambda: ["#historiasbiblicas", "#biblia", "#fe", "#shorts"])
    cta_examples: list[str] = field(default_factory=list)
    seed_topics: list[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "AppConfig":
        load_dotenv(dotenv_path=env_path)

        raw_order = os.getenv(
            "VISUAL_PROVIDER_ORDER",
            ",".join(DEFAULT_VISUAL_CASCADE),
        )
        parsed_order = [p.strip().lower() for p in raw_order.split(",") if p.strip()]
        if not parsed_order:
            parsed_order = list(DEFAULT_VISUAL_CASCADE)

        music_flag = os.getenv("MUSIC_ENABLED", "true").strip().lower()
        music_enabled = music_flag not in ("0", "false", "no", "off", "nao")

        char_consistency_flag = os.getenv("CHARACTER_CONSISTENCY", "true").strip().lower()
        character_consistency = char_consistency_flag not in ("0", "false", "no", "off", "nao")
        fooocus_char_mode = os.getenv("FOOOCUS_CHARACTER_MODE", "faceswap_ip").strip().lower()
        if fooocus_char_mode not in ("faceswap_ip", "ip_only", "off"):
            fooocus_char_mode = "faceswap_ip"

        return cls(
            llm_provider=os.getenv("LLM_PROVIDER", "auto").strip().lower(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
            groq_model=os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip(),
            visual_provider=os.getenv("VISUAL_PROVIDER", "auto").strip().lower(),
            visual_provider_order=parsed_order,
            visual_style=os.getenv("VISUAL_STYLE", "3d").strip().lower(),
            visual_shots_per_scene=clamp_shots_per_scene(os.getenv("VISUAL_SHOTS_PER_SCENE", "2")),
            character_consistency=character_consistency,
            fooocus_character_mode=fooocus_char_mode,
            fooocus_api_url=os.getenv("FOOOCUS_API_URL", "").strip().rstrip("/"),
            fooocus_performance=os.getenv("FOOOCUS_PERFORMANCE", "Speed").strip(),
            google_image_model=os.getenv("GOOGLE_IMAGE_MODEL", "gemini-3.1-flash-image").strip(),
            cloudflare_account_id=os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip(),
            cloudflare_api_token=os.getenv("CLOUDFLARE_API_TOKEN", "").strip(),
            cloudflare_image_model=os.getenv(
                "CLOUDFLARE_IMAGE_MODEL", "@cf/black-forest-labs/flux-1-schnell"
            ).strip(),
            huggingface_api_key=os.getenv("HUGGINGFACE_API_KEY", "").strip(),
            huggingface_image_model=os.getenv(
                "HUGGINGFACE_IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell"
            ).strip(),
            pexels_api_key=os.getenv("PEXELS_API_KEY", "").strip(),
            pollinations_model=os.getenv("POLLINATIONS_MODEL", "zimage").strip(),
            pollinations_api_key=os.getenv("POLLINATIONS_API_KEY", "").strip(),
            tts_voice=os.getenv("TTS_VOICE", "pt-BR-AntonioNeural").strip(),
            tts_rate=os.getenv("TTS_RATE", "-2%").strip(),
            tts_pitch=os.getenv("TTS_PITCH", "-4Hz").strip(),
            scene_pause_seconds=float(os.getenv("SCENE_PAUSE_SECONDS", "0.32")),
            music_enabled=music_enabled,
            music_volume=float(os.getenv("MUSIC_VOLUME", "0.18")),
            music_dir=Path(os.getenv("MUSIC_DIR", "assets/music")),
            channel_name=os.getenv("CHANNEL_NAME", "Contos Religiosos").strip(),
            channel_handle=os.getenv("CHANNEL_HANDLE", "@contosreligiosos254").strip(),
            video_width=int(os.getenv("VIDEO_WIDTH", "1080")),
            video_height=int(os.getenv("VIDEO_HEIGHT", "1920")),
            video_fps=int(os.getenv("VIDEO_FPS", "30")),
            target_duration_seconds=int(os.getenv("TARGET_DURATION_SECONDS", "72")),
            caption_words_per_chunk=int(os.getenv("CAPTION_WORDS_PER_CHUNK", "3")),
            caption_highlight_color=os.getenv("CAPTION_HIGHLIGHT_COLOR", "#FFD447").strip(),
            caption_text_color=os.getenv("CAPTION_TEXT_COLOR", "#FFFFFF").strip(),
            caption_stroke_color=os.getenv("CAPTION_STROKE_COLOR", "#000000").strip(),
            caption_font_size=int(os.getenv("CAPTION_FONT_SIZE", "72")),
            output_dir=Path(os.getenv("OUTPUT_DIR", "output")),
        )

    def resolve_llm_provider(self) -> str:
        if self.llm_provider != "auto":
            return self.llm_provider
        if self.gemini_api_key:
            return "gemini"
        if self.cloudflare_api_token:
            return "cloudflare"
        if self.groq_api_key:
            return "groq"
        return "pollinations"

    def is_visual_provider_configured(self, provider: str) -> bool:
        if provider == "fooocus":
            return bool(self.fooocus_api_url)
        if provider == "google":
            return bool(self.gemini_api_key)
        if provider == "cloudflare":
            return bool(self.cloudflare_api_token)
        if provider == "huggingface":
            return bool(self.huggingface_api_key)
        if provider == "pexels":
            return bool(self.pexels_api_key)
        if provider == "pollinations":
            return True
        return False

    def resolve_visual_cascade(self) -> list[str]:
        """Retorna a lista ordenada de provedores visuais a tentar (com failover automático)."""
        if self.visual_provider != "auto":
            if self.visual_provider == "hybrid":
                return ["pexels", "cloudflare", "pollinations", "google", "huggingface"]
            rest = [p for p in self.visual_provider_order if p != self.visual_provider]
            return [self.visual_provider, *[p for p in rest if self.is_visual_provider_configured(p)]]

        configured = [p for p in self.visual_provider_order if self.is_visual_provider_configured(p)]
        if not configured:
            return ["pollinations"]
        return configured
