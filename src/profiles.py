from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
PROFILES_DIR = ROOT_DIR / "profiles"
PROFILES_FILE = PROFILES_DIR / "profiles.json"
DEFAULT_PROFILE_ID = "biblico"

_PROFILES_LOCK = threading.Lock()


SUPPORTED_LANGUAGES: dict[str, dict[str, Any]] = {
    "pt-BR": {
        "label": "🇧🇷 Português (Brasil)",
        "flag": "🇧🇷",
        "llm_name": "Português do Brasil",
        "youtube_lang": "pt-BR",
        "default_voice": "pt-BR-AntonioNeural",
        "rotation_voices": ("pt-BR-AntonioNeural", "pt-BR-FranciscaNeural"),
        "voices": [
            {"id": "pt-BR-AntonioNeural", "label": "Antônio (Masculina Grave)"},
            {"id": "pt-BR-FranciscaNeural", "label": "Francisca (Feminina Emotiva)"},
            {"id": "pt-BR-ThalitaMultilingualNeural", "label": "Thalita (Feminina Moderna)"},
        ],
    },
    "en-US": {
        "label": "🇺🇸 English (US / Global)",
        "flag": "🇺🇸",
        "llm_name": "English (US)",
        "youtube_lang": "en",
        "default_voice": "en-US-ChristopherNeural",
        "rotation_voices": ("en-US-ChristopherNeural", "en-US-AvaMultilingualNeural"),
        "voices": [
            {"id": "en-US-ChristopherNeural", "label": "Christopher (Deep Cinematic Male)"},
            {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew (Warm Storyteller Male)"},
            {"id": "en-GB-RyanNeural", "label": "Ryan (British — Dark / Mystery / Stoic)"},
            {"id": "en-US-AvaMultilingualNeural", "label": "Ava (Expressive Female)"},
            {"id": "en-US-GuyNeural", "label": "Guy (Documentary Male)"},
        ],
    },
    "es-ES": {
        "label": "🇪🇸 Español",
        "flag": "🇪🇸",
        "llm_name": "Español neutro",
        "youtube_lang": "es",
        "default_voice": "es-ES-AlvaroNeural",
        "rotation_voices": ("es-ES-AlvaroNeural", "es-ES-ElviraNeural"),
        "voices": [
            {"id": "es-ES-AlvaroNeural", "label": "Álvaro (Masculina Grave)"},
            {"id": "es-MX-JorgeNeural", "label": "Jorge (Español Latino)"},
            {"id": "es-ES-ElviraNeural", "label": "Elvira (Feminina Emotiva)"},
        ],
    },
}


NICHE_CTAS_BY_LANG: dict[str, dict[str, list[str]]] = {
    "en-US": {
        "biblico": [
            "If this scripture strengthened your faith today, follow the channel for more Bible stories like this every day.",
            "There are dozens of powerful untold stories in the Bible — follow the channel so you don't miss the next one.",
            "Save this video for hard days and follow the channel for a new inspiring Bible story every day.",
            "Share this with someone who needs encouragement today and follow the channel for more stories from Scripture.",
        ],
        "terror": [
            "If you love eerie stories that keep you awake at night, follow the channel for more dark tales like this.",
            "Don't watch the next one alone — follow the channel, another chilling story is coming soon.",
            "Would you have stayed until morning? Comment below and follow the channel for more horror and suspense.",
            "If you caught the chilling detail at the end, leave a comment and follow the channel for the next tale.",
        ],
        "misterio": [
            "History is full of unexplained enigmas — follow the channel to uncover the next true mystery.",
            "What is your theory about what really happened? Comment below and follow the channel for more unexplained cases.",
            "Share this with someone who loves real-life mysteries and follow the channel for the next episode.",
        ],
        "autoajuda": [
            "If this insight shifted your perspective today, follow the channel for daily lessons in mental strength and wisdom.",
            "Save this video for tough moments and follow the channel to sharpen your mind every single day.",
            "Send this to someone who needs this reminder today and follow the channel for the next reflection.",
        ],
        "livre": [
            "If this story kept you hooked until the end, follow the channel for more stories like this.",
            "Share this with someone who will love it and follow the channel so you never miss the next story.",
            "What did you think of that ending? Comment below and follow the channel for more captivating stories.",
        ],
    },
    "es-ES": {
        "biblico": [
            "Si esta historia fortaleció tu fe hoy, sigue el canal para más historias bíblicas como esta cada día.",
            "Aún quedan muchas historias poco conocidas en la Biblia — sigue el canal para no perderte la próxima.",
            "Guarda este video para los días difíciles y sigue el canal para recibir una nueva historia de fe cada día.",
        ],
        "terror": [
            "Si te gustan los relatos que quitan el sueño, sigue el canal para más historias oscuras como esta.",
            "No escuches la próxima historia solo: sigue el canal porque un nuevo relato aterrador ya viene en camino.",
            "¿Te atreverías a entrar ahí? Comenta abajo y sigue el canal para más terror y suspenso.",
        ],
        "misterio": [
            "La historia está llena de enigmas sin explicación — sigue el canal para descubrir el próximo misterio.",
            "¿Cuál es tu teoría? Escríbela en los comentarios y sigue el canal para más casos reales inexplicables.",
        ],
        "autoajuda": [
            "Si esta reflexión abrió tu mente hoy, sigue el canal para más lecciones de fortaleza mental cada día.",
            "Guarda este video para los momentos difíciles y sigue el canal para crecer un poco más cada día.",
        ],
        "livre": [
            "Si esta historia te atrapó hasta el final, sigue el canal para más historias como esta.",
            "Compártelo con alguien a quien le gustará y sigue el canal para no perderte la próxima historia.",
        ],
    },
}

NICHE_HASHTAGS_BY_LANG: dict[str, dict[str, list[str]]] = {
    "en-US": {
        "biblico": ["#biblestories", "#bible", "#faith", "#god", "#shorts"],
        "terror": ["#horrorstories", "#scarystories", "#darkstories", "#creepy", "#shorts"],
        "misterio": ["#mystery", "#unexplained", "#truestories", "#history", "#shorts"],
        "autoajuda": ["#stoicism", "#selfimprovement", "#mindset", "#wisdom", "#shorts"],
        "livre": ["#storytime", "#stories", "#cinematic", "#shorts"],
    },
    "es-ES": {
        "biblico": ["#historiasbiblicas", "#biblia", "#fe", "#dios", "#shorts"],
        "terror": ["#terror", "#historiasdeterror", "#miedo", "#suspenso", "#shorts"],
        "misterio": ["#misterio", "#historiasreales", "#enigmas", "#shorts"],
        "autoajuda": ["#estoicismo", "#autoayuda", "#mentalidad", "#shorts"],
        "livre": ["#historias", "#relatos", "#shorts"],
    },
}


def normalize_language(lang: str | None) -> str:
    raw = (lang or "pt-BR").strip()
    if raw in SUPPORTED_LANGUAGES:
        return raw
    low = raw.lower()
    if low.startswith("en"):
        return "en-US"
    if low.startswith("es"):
        return "es-ES"
    return "pt-BR"


def get_language_meta(lang: str | None) -> dict[str, Any]:
    return SUPPORTED_LANGUAGES[normalize_language(lang)]


def get_rotation_voices(lang: str | None) -> tuple[str, ...]:
    return tuple(get_language_meta(lang)["rotation_voices"])


NICHE_SEED_TOPICS: dict[str, list[str]] = {
    "terror": [
        "O andar secreto de um hotel abandonado onde o elevador sempre para às 3h14 da manhã",
        "A casa no fim da estrada rural onde o relógio parou na noite em que a família sumiu",
        "O vigia noturno de um museu antigo que ouviu passos vindo de uma sala lacrada há 40 anos",
        "O rádio amador que captou uma transmissão pedindo socorro de um navio desaparecido em 1947",
        "A fotografia antiga encontrada no porão onde uma pessoa a mais aparece a cada dia",
        "O último passageiro do trem da meia-noite que nunca desce em estação nenhuma",
        "O faroleiro solitário que anotou no diário que alguém batia na porta pelo lado de fora da ilha",
        "A fita VHS sem rótulo encontrada numa casa fechada que mostrava a própria sala por dentro",
        "O espelho antigo comprado em leilão que refletia o quarto sempre dois segundos atrasado",
        "A aldeia esquecida nas montanhas onde os moradores trancam as janelas antes do pôr do sol",
        "O hospital desativado onde o monitor cardíaco do quarto 208 ainda apita sem energia",
        "A carta entregue 30 anos depois alertando para nunca abrir o alçapão do sótão",
        "O túnel de trem fechado em 1962 de onde ainda se ouve o apito em noites de neblina",
        "O telefonema recebido de um número desconectado descrevendo o que acontecia dentro de casa",
        "A boneca de porcelana devolvida três vezes pelo correio sem remetente",
        "O caminhoneiro que deu carona numa rodovia deserta e percebeu que o banco estava vazio",
        "A cabana na floresta nevada onde havia pegadas entrando na porta, mas nenhuma saindo",
        "O diário do mergulhador que encontrou uma escadaria de pedra no fundo de um lago escuro",
    ],
    "misterio": [
        "O mistério do navio fantasma Mary Celeste encontrado intacto e sem tripulação no Atlântico (1872)",
        "O desaparecimento dos três faroleiros das Ilhas Flannan sem nenhum sinal de luta (1900)",
        "O enigma do manuscrito Voynich que ninguém conseguiu decifrar em 600 anos",
        "O caso D. B. Cooper: o homem que saltou de um avião com 200 mil dólares e sumiu no ar (1971)",
        "O mistério da colônia perdida de Roanoke onde 115 pessoas desapareceram deixando uma palavra na árvore (1590)",
        "O sinal Wow! captado do espaço profundo em 1977 que durou 72 segundos e nunca se repetiu",
        "A cidade subterrânea de Derinkuyu construída para abrigar 20 mil pessoas debaixo da terra",
        "O incidente do Passo Dyatlov nos Montes Urais em uma noite congelante (1959)",
        "O mecanismo de Anticítera: o computador astronômico de 2 mil anos encontrado no fundo do mar",
        "O homem de Taured que apareceu no aeroporto de Tóquio com passaporte de um país inexistente",
        "As esferas gigantes de pedra perfeitas da Costa Rica cuja origem ainda intriga arqueólogos",
        "O desaparecimento inexplicável do voo 19 no Triângulo das Bermudas (1945)",
        "A biblioteca perdida de Alexandria e os segredos que desapareceram com o incêndio",
        "O código de Beale: o tesouro milionário cifrado há dois séculos que ninguém encontrou",
        "A ilha de Páscoa e como estátuas gigantes foram movidas por quilômetros sem máquinas",
    ],
    "autoajuda": [
        "A regra estoica de Marco Aurélio para manter a mente inabalável diante do caos",
        "Por que o silêncio estratégico vale mais do que tentar provar seu valor para quem não escuta",
        "A lição de Sêneca sobre como sofremos muito mais na imaginação do que na realidade",
        "O poder invisível de fazer 1% todos os dias quando ninguém está aplaudindo",
        "Como Epicteto transformou o cativeiro na maior escola de liberdade mental da história",
        "Por que controlar suas reações é a forma mais rara de poder em um mundo ansioso",
        "A metáfora do bambu chinês: anos criando raízes invisíveis antes de crescer de uma vez",
        "O erro silencioso de esperar motivação em vez de construir disciplina simples",
        "Como o hábito de dizer não protege sua energia, seu foco e sua paz",
        "A diferença entre estar ocupado o dia inteiro e realmente avançar na direção certa",
        "Por que o medo do julgamento alheio destrói mais sonhos do que o fracasso",
        "A arte japonesa do Kintsugi: transformar cicatrizes e quedas em força e valor",
        "O exercício mental de 60 segundos que desarma a ansiedade antes de uma decisão difícil",
        "Por que pessoas verdadeiramente fortes não precisam levantar a voz",
        "Como recomeçar do zero sem carregar a culpa do tempo que passou",
    ],
}


NICHE_TEMPLATES: dict[str, dict[str, Any]] = {
    "biblico": {
        "label": "Histórias Bíblicas",
        "emoji": "📖",
        "description": "Passagens e personagens bíblicos narrados com emoção, respeito e impacto cinematográfico.",
        "niche_description": (
            "Histórias e passagens bíblicas reais (Antigo e Novo Testamento), contadas com fidelidade às Escrituras, "
            "profundidade emocional, ritmo de cinema e uma aplicação espiritual inspiradora no desfecho."
        ),
        "tone_instructions": (
            "Narração solene, envolvente e respeitosa em português do Brasil, com ritmo dramático e reflexivo."
        ),
        "default_style": "3d",
        "music_mood": "celestial",
        "default_voice": "pt-BR-AntonioNeural",
        "tts_rate": "-2%",
        "tts_pitch": "-4Hz",
        "caption_highlight_color": "#FFD447",
        "show_top_badge": True,
        "top_badge_hint": "Referência bíblica curta (ex: Daniel 6:16-23)",
        "default_hashtags": ["#historiasbiblicas", "#biblia", "#fe", "#shorts"],
        "cta_examples": [
            "Se essa passagem fortaleceu a sua fé, siga o canal para mais histórias bíblicas como essa todos os dias.",
            "Ainda existem muitas histórias pouco conhecidas na Bíblia que vão te surpreender — siga o canal para não perder a próxima.",
            "Salve este vídeo para os dias difíceis e siga o canal para acompanhar uma nova história de fé a cada episódio.",
            "Envie para alguém que precisa ouvir essa palavra hoje e siga o canal para mais histórias das Escrituras.",
        ],
    },
    "terror": {
        "label": "Terror & Sombrio",
        "emoji": "👻",
        "description": "Contos sombrios, terror psicológico, suspense arrepiante e lendas urbanas cinematográficas.",
        "niche_description": (
            "Histórias curtas de terror psicológico, suspense sobrenatural, lendas urbanas sombrias e relatos arrepiantes. "
            "Construa tensão crescente desde a primeira frase, atmosfera claustrofóbica, detalhes sensoriais perturbadores "
            "(som, sombra, silêncio) e uma reviravolta final de gelar a espinha — sem gore explícito ou violação de diretrizes."
        ),
        "tone_instructions": (
            "Narração sombria, tensa e hipnótica em português do Brasil, com frases curtas nos momentos de susto, "
            "pausas dramáticas e tom de mistério sussurrado."
        ),
        "default_style": "3d_sombrio",
        "music_mood": "terror",
        "default_voice": "pt-BR-AntonioNeural",
        "tts_rate": "-5%",
        "tts_pitch": "-8Hz",
        "caption_highlight_color": "#FF4D4D",
        "show_top_badge": False,
        "top_badge_hint": "Rótulo curto opcional (ex: RELATO #14 ou 03:14 AM) ou vazio",
        "default_hashtags": ["#terror", "#historiadeterror", "#sombrio", "#suspense", "#shorts"],
        "cta_examples": [
            "Se você gosta de relatos que tiram o sono, siga o canal para mais histórias sombrias como essa.",
            "Não ouça o próximo sozinho: siga o canal que um novo relato arrepiante já está chegando.",
            "Você teria coragem de entrar lá? Comente abaixo e siga o canal para mais histórias de terror e suspense.",
            "Se você notou o detalhe escondido no final, escreva nos comentários e siga o canal para o próximo relato.",
        ],
    },
    "misterio": {
        "label": "Mistério & Histórias Reais",
        "emoji": "🕵️",
        "description": "Enigmas históricos, desaparecimentos reais, casos inexplicáveis e segredos antigos.",
        "niche_description": (
            "Histórias reais misteriosas, enigmas históricos, casos inexplicáveis e segredos esquecidos pelo tempo. "
            "Use estilo investigativo de documentário rápido: fatos concretos, pistas intrigantes, tensão narrativa "
            "e uma pergunta provocativa no final."
        ),
        "tone_instructions": (
            "Narração investigativa, intrigante e envolvente estilo documentário cinematográfico em português do Brasil."
        ),
        "default_style": "noir",
        "music_mood": "tensao",
        "default_voice": "pt-BR-AntonioNeural",
        "tts_rate": "-3%",
        "tts_pitch": "-5Hz",
        "caption_highlight_color": "#38BDF8",
        "show_top_badge": True,
        "top_badge_hint": "Data ou local curto do caso (ex: ATLÂNTICO • 1872)",
        "default_hashtags": ["#misterio", "#historiasreais", "#enigmas", "#suspense", "#shorts"],
        "cta_examples": [
            "O mundo está cheio de enigmas que quase ninguém conhece — siga o canal para descobrir o próximo mistério.",
            "Qual é a sua teoria? Escreva nos comentários e siga o canal para mais histórias reais inexplicáveis.",
            "Compartilhe com quem adora mistérios reais e siga o canal para não perder o próximo caso.",
        ],
    },
    "autoajuda": {
        "label": "Autoajuda & Estoicismo",
        "emoji": "🧠",
        "description": "Reflexões profundas, filosofia estoica, disciplina, inteligência emocional e superação.",
        "niche_description": (
            "Vídeos curtos de autoajuda inteligente, filosofia estoica, psicologia prática e desenvolvimento pessoal. "
            "Comece com uma verdade incômoda ou metáfora memorável, desenvolva uma história/parábola concreta "
            "e entregue uma virada prática de mentalidade que gera reflexão imediata."
        ),
        "tone_instructions": (
            "Narração firme, calma, profunda e inspiradora em português do Brasil, como um mentor experiente."
        ),
        "default_style": "realista",
        "music_mood": "calmo",
        "default_voice": "pt-BR-AntonioNeural",
        "tts_rate": "-2%",
        "tts_pitch": "-3Hz",
        "caption_highlight_color": "#FDE047",
        "show_top_badge": False,
        "top_badge_hint": "Tag curta opcional (ex: LIÇÃO ESTOICA) ou vazio",
        "default_hashtags": ["#estoicismo", "#autoajuda", "#mentalidade", "#disciplina", "#shorts"],
        "cta_examples": [
            "Se essa reflexão fez sentido hoje, siga o canal para mais lições de força mental e sabedoria todos os dias.",
            "Salve este vídeo para os momentos difíceis e siga o canal para evoluir um pouco mais a cada história.",
            "Envie para alguém que precisa ouvir esse lembrete hoje e siga o canal para a próxima reflexão.",
        ],
    },
    "livre": {
        "label": "Personalizado / Livre",
        "emoji": "✨",
        "description": "Controle total: defina qualquer nicho, tom, regras ou cole histórias para resumir.",
        "niche_description": (
            "Histórias curtas envolventes e cinematográficas sobre o tema ou texto fornecido pelo criador, "
            "com gancho forte nos 3 primeiros segundos, narrativa visual imersiva e desfecho marcante."
        ),
        "tone_instructions": (
            "Narração envolvente e cinematográfica em português do Brasil, adaptada ao clima da história."
        ),
        "default_style": "3d",
        "music_mood": "epico",
        "default_voice": "pt-BR-AntonioNeural",
        "tts_rate": "-2%",
        "tts_pitch": "-4Hz",
        "caption_highlight_color": "#FFD447",
        "show_top_badge": False,
        "top_badge_hint": "Etiqueta curta opcional no topo ou vazio",
        "default_hashtags": ["#historias", "#narracao", "#cinema", "#shorts"],
        "cta_examples": [
            "Se essa história prendeu você até o final, siga o canal para mais histórias como essa.",
            "Compartilhe com alguém que vai gostar e siga o canal para não perder a próxima história.",
            "O que você achou desse desfecho? Comente abaixo e siga o canal para mais histórias incríveis como essa.",
        ],
    },
}


def slugify_profile_id(name: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return (cleaned[:32] or "canal")


@dataclass
class ChannelProfile:
    id: str
    name: str
    handle: str = ""
    language: str = "pt-BR"
    niche_key: str = "livre"
    emoji: str = "🎬"
    niche_description: str = ""
    tone_instructions: str = ""
    default_style: str = "3d"
    music_mood: str = "celestial"
    default_voice: str = "pt-BR-AntonioNeural"
    tts_rate: str = "-2%"
    tts_pitch: str = "-4Hz"
    caption_highlight_color: str = "#FFD447"
    show_top_badge: bool = False
    default_hashtags: list[str] = field(default_factory=lambda: ["#historias", "#shorts"])
    cta_examples: list[str] = field(default_factory=list)
    seed_topics: list[str] = field(default_factory=list)
    legacy_root_paths: bool = False

    @property
    def base_dir(self) -> Path:
        return ROOT_DIR if self.legacy_root_paths else (PROFILES_DIR / self.id)

    @property
    def output_dir(self) -> Path:
        return (ROOT_DIR / "output") if self.legacy_root_paths else (self.base_dir / "output")

    @property
    def credentials_dir(self) -> Path:
        return (ROOT_DIR / "credentials") if self.legacy_root_paths else (self.base_dir / "credentials")

    @property
    def agenda_path(self) -> Path:
        return self.output_dir / "agenda.json"

    @property
    def autopilot_path(self) -> Path:
        return self.output_dir / "piloto_config.json"

    @property
    def history_path(self) -> Path:
        return self.output_dir / "historico.json"

    def ensure_dirs(self) -> None:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.credentials_dir.mkdir(parents=True, exist_ok=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "handle": self.handle,
            "language": self.language,
            "niche_key": self.niche_key,
            "emoji": self.emoji,
            "niche_description": self.niche_description,
            "tone_instructions": self.tone_instructions,
            "default_style": self.default_style,
            "music_mood": self.music_mood,
            "default_voice": self.default_voice,
            "tts_rate": self.tts_rate,
            "tts_pitch": self.tts_pitch,
            "caption_highlight_color": self.caption_highlight_color,
            "show_top_badge": self.show_top_badge,
            "default_hashtags": list(self.default_hashtags),
            "cta_examples": list(self.cta_examples),
            "seed_topics": list(self.seed_topics),
            "legacy_root_paths": self.legacy_root_paths,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChannelProfile":
        niche_key = str(data.get("niche_key") or "livre").strip().lower()
        tpl = NICHE_TEMPLATES.get(niche_key, NICHE_TEMPLATES["livre"])
        lang = normalize_language(data.get("language"))
        lang_meta = get_language_meta(lang)

        default_tags = (
            NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key)
            or list(tpl["default_hashtags"])
        )
        hashtags_raw = data.get("default_hashtags")
        if isinstance(hashtags_raw, str):
            hashtags = [h.strip() for h in re.split(r"[\s,]+", hashtags_raw) if h.strip()]
        elif isinstance(hashtags_raw, list):
            hashtags = [str(h).strip() for h in hashtags_raw if str(h).strip()]
        else:
            hashtags = list(default_tags)
        hashtags = [h if h.startswith("#") else f"#{h}" for h in hashtags] or list(default_tags)

        seed_raw = data.get("seed_topics")
        if isinstance(seed_raw, str):
            seeds = [s.strip() for s in seed_raw.splitlines() if s.strip()]
        elif isinstance(seed_raw, list):
            seeds = [str(s).strip() for s in seed_raw if str(s).strip()]
        else:
            seeds = []

        default_ctas = (
            NICHE_CTAS_BY_LANG.get(lang, {}).get(niche_key)
            or list(tpl.get("cta_examples") or [])
        )
        cta_raw = data.get("cta_examples")
        if isinstance(cta_raw, str):
            ctas = [c.strip() for c in cta_raw.splitlines() if c.strip()]
        elif isinstance(cta_raw, list) and cta_raw:
            ctas = [str(c).strip() for c in cta_raw if str(c).strip()]
        else:
            ctas = list(default_ctas)

        raw_voice = str(data.get("default_voice") or "").strip()
        if not raw_voice:
            raw_voice = str(lang_meta["default_voice"])

        return cls(
            id=str(data.get("id") or DEFAULT_PROFILE_ID).strip(),
            name=str(data.get("name") or tpl["label"]).strip(),
            handle=str(data.get("handle") or "").strip(),
            language=lang,
            niche_key=niche_key,
            emoji=str(data.get("emoji") or tpl["emoji"]).strip() or "🎬",
            niche_description=str(data.get("niche_description") or tpl["niche_description"]).strip(),
            tone_instructions=str(data.get("tone_instructions") or tpl["tone_instructions"]).strip(),
            default_style=str(data.get("default_style") or tpl["default_style"]).strip().lower(),
            music_mood=str(data.get("music_mood") or tpl["music_mood"]).strip().lower(),
            default_voice=raw_voice,
            tts_rate=str(data.get("tts_rate") or tpl["tts_rate"]).strip(),
            tts_pitch=str(data.get("tts_pitch") or tpl["tts_pitch"]).strip(),
            caption_highlight_color=str(
                data.get("caption_highlight_color") or tpl["caption_highlight_color"]
            ).strip(),
            show_top_badge=bool(
                data["show_top_badge"] if "show_top_badge" in data else tpl["show_top_badge"]
            ),
            default_hashtags=hashtags,
            cta_examples=ctas,
            seed_topics=seeds,
            legacy_root_paths=bool(data.get("legacy_root_paths", False)),
        )

    def apply_to_config(self, config: Any) -> Any:
        """Aplica as configurações deste perfil (paths, idioma, nicho, estilo, trilha, voz, marca) em um AppConfig."""
        self.ensure_dirs()
        config.output_dir = self.output_dir
        config.channel_name = self.name
        config.channel_handle = self.handle
        config.language = self.language
        config.visual_style = self.default_style
        config.tts_voice = self.default_voice
        config.tts_rate = self.tts_rate
        config.tts_pitch = self.tts_pitch
        config.caption_highlight_color = self.caption_highlight_color
        config.music_mood = self.music_mood
        config.profile_id = self.id
        config.niche_key = self.niche_key
        config.niche_description = self.niche_description
        config.tone_instructions = self.tone_instructions
        config.show_top_badge = self.show_top_badge
        config.default_hashtags = list(self.default_hashtags)
        config.cta_examples = list(self.cta_examples)
        config.seed_topics = list(self.seed_topics)
        return config


def _build_default_biblico_profile() -> ChannelProfile:
    from src.config import AppConfig

    env_cfg = AppConfig.from_env(ROOT_DIR / ".env")
    tpl = NICHE_TEMPLATES["biblico"]
    return ChannelProfile(
        id=DEFAULT_PROFILE_ID,
        name=env_cfg.channel_name or "Contos Religiosos",
        handle=env_cfg.channel_handle or "@contosreligiosos254",
        niche_key="biblico",
        emoji=tpl["emoji"],
        niche_description=tpl["niche_description"],
        tone_instructions=tpl["tone_instructions"],
        default_style=env_cfg.visual_style or tpl["default_style"],
        music_mood=tpl["music_mood"],
        default_voice=env_cfg.tts_voice or tpl["default_voice"],
        tts_rate=env_cfg.tts_rate or tpl["tts_rate"],
        tts_pitch=env_cfg.tts_pitch or tpl["tts_pitch"],
        caption_highlight_color=env_cfg.caption_highlight_color or tpl["caption_highlight_color"],
        show_top_badge=True,
        default_hashtags=list(tpl["default_hashtags"]),
        cta_examples=list(tpl["cta_examples"]),
        seed_topics=[],
        legacy_root_paths=True,
    )


def _save_profiles_unlocked(profiles: list[ChannelProfile]) -> None:
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PROFILES_FILE.with_suffix(".json.tmp")
    payload = [p.to_dict() for p in profiles]
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, PROFILES_FILE)


def _load_profiles_unlocked() -> list[ChannelProfile]:
    if not PROFILES_FILE.is_file():
        default_p = _build_default_biblico_profile()
        _save_profiles_unlocked([default_p])
        return [default_p]
    try:
        raw = json.loads(PROFILES_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, list) and raw:
            profiles = [ChannelProfile.from_dict(item) for item in raw if isinstance(item, dict)]
            if profiles:
                # Garante que o perfil padrão original continue com legacy_root_paths=True
                for p in profiles:
                    if p.id == DEFAULT_PROFILE_ID:
                        p.legacy_root_paths = True
                return profiles
    except Exception:
        pass
    default_p = _build_default_biblico_profile()
    _save_profiles_unlocked([default_p])
    return [default_p]


def list_profiles() -> list[ChannelProfile]:
    with _PROFILES_LOCK:
        return _load_profiles_unlocked()


def get_profile(profile_id: str | None = None) -> ChannelProfile:
    target = (profile_id or DEFAULT_PROFILE_ID).strip() or DEFAULT_PROFILE_ID
    profiles = list_profiles()
    for p in profiles:
        if p.id == target:
            return p
    return profiles[0]


def create_profile(payload: dict[str, Any]) -> ChannelProfile:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("Informe o nome do perfil / canal.")
    niche_key = str(payload.get("niche_key") or "livre").strip().lower()
    if niche_key not in NICHE_TEMPLATES:
        niche_key = "livre"

    with _PROFILES_LOCK:
        profiles = _load_profiles_unlocked()
        existing_ids = {p.id for p in profiles}
        base_id = slugify_profile_id(str(payload.get("id") or name))
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f"{base_id}_{suffix}"
            suffix += 1

        lang = normalize_language(payload.get("language"))
        merged = dict(NICHE_TEMPLATES[niche_key])
        if lang != "pt-BR":
            merged["default_voice"] = get_language_meta(lang)["default_voice"]
            merged["default_hashtags"] = list(
                NICHE_HASHTAGS_BY_LANG.get(lang, {}).get(niche_key, merged["default_hashtags"])
            )
            merged["cta_examples"] = list(
                NICHE_CTAS_BY_LANG.get(lang, {}).get(niche_key, merged.get("cta_examples") or [])
            )
        merged.update({k: v for k, v in payload.items() if v is not None and v != ""})
        merged["id"] = pid
        merged["name"] = name
        merged["language"] = lang
        merged["niche_key"] = niche_key
        merged["legacy_root_paths"] = False
        if "show_top_badge" in payload:
            merged["show_top_badge"] = bool(payload["show_top_badge"])

        profile = ChannelProfile.from_dict(merged)
        profile.ensure_dirs()
        profiles.append(profile)
        _save_profiles_unlocked(profiles)
        return profile


def update_profile(profile_id: str, payload: dict[str, Any]) -> ChannelProfile:
    pid = (profile_id or "").strip()
    with _PROFILES_LOCK:
        profiles = _load_profiles_unlocked()
        for idx, existing in enumerate(profiles):
            if existing.id == pid:
                merged = existing.to_dict()
                old_lang = existing.language
                for key in (
                    "name",
                    "handle",
                    "language",
                    "niche_key",
                    "emoji",
                    "niche_description",
                    "tone_instructions",
                    "default_style",
                    "music_mood",
                    "default_voice",
                    "tts_rate",
                    "tts_pitch",
                    "caption_highlight_color",
                    "show_top_badge",
                    "default_hashtags",
                    "cta_examples",
                    "seed_topics",
                ):
                    if key in payload and payload[key] is not None:
                        merged[key] = payload[key]
                new_lang = normalize_language(merged.get("language"))
                new_niche = str(merged.get("niche_key") or existing.niche_key).strip().lower()
                if new_lang != old_lang and "cta_examples" not in payload:
                    merged["cta_examples"] = list(
                        NICHE_CTAS_BY_LANG.get(new_lang, {}).get(
                            new_niche,
                            NICHE_TEMPLATES.get(new_niche, NICHE_TEMPLATES["livre"]).get("cta_examples") or [],
                        )
                    )
                merged["id"] = existing.id
                merged["legacy_root_paths"] = existing.legacy_root_paths
                updated = ChannelProfile.from_dict(merged)
                updated.ensure_dirs()
                profiles[idx] = updated
                _save_profiles_unlocked(profiles)
                return updated
    raise ValueError(f"Perfil '{profile_id}' não encontrado.")


def delete_profile(profile_id: str) -> bool:
    pid = (profile_id or "").strip()
    if pid == DEFAULT_PROFILE_ID:
        raise ValueError("O perfil principal 'biblico' não pode ser excluído (você pode editá-lo).")
    with _PROFILES_LOCK:
        profiles = _load_profiles_unlocked()
        kept = [p for p in profiles if p.id != pid]
        if len(kept) == len(profiles):
            return False
        _save_profiles_unlocked(kept)
        return True
