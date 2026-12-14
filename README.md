# AutoVideo AI Studio — Estúdio Multi-Nicho 9:16 com Fooocus Colab, 12 Imagens e Piloto Automático

Estúdio completo em Python para criação, renderização e agendamento automático de vídeos verticais **9:16 (`1080×1920`, >62s elegíveis à monetização)** para **YouTube Shorts**, **TikTok** e **Kwai** — com suporte a **múltiplos canais/nichos isolados** (Bíblico, Terror/Sombrio, Mistério, Autoajuda/Estoicismo ou Livre), **modo Resumir História** e geração de imagens via **Fooocus no Google Colab (GPU T4 gratuita)** com cascata de failover.

> **Versão exclusivamente bíblica preservada:** a tag Git `v1.0-biblico` marca o ponto de restauração anterior à evolução multi-nicho.

---

## Principais Recursos

- **Interface Minimalista em 3 Abas ([`web/index.html`](web/index.html)):**
  - **`🎬 Criar`**: alterna entre **Vídeo Único** (com *Resumir História* e *Opções avançadas* recolhidos) e **Lote Semanal (Fooocus)**.
  - **`📅 Postagens`**: lista todos os **🎵 Pendentes no TikTok** (com botões 1-clique **🌐 TikTok Studio**, **🎵 Enviar API** e **✅ OK**) + **📋 Fila de Agendamentos** filtrável.
  - **`⚙️ Canais & Contas`**: gerencia perfis/nichos isolados e conexões YouTube/TikTok por canal.
- **Perfis & Nichos Isolados:**
  - Crie quantos canais quiser pelo Painel Web (`CRIAR_VIDEO.bat`), cada um com pasta de vídeos nomeada pelo título da história, `historico.json`, `agenda.json`, `piloto_config.json` e **contas YouTube/TikTok próprias** em `profiles/<id>/`.
  - O perfil padrão **`biblico` (Contos Religiosos)** preserva integralmente `output/` e `credentials/`.
  - Modelos prontos: **📖 Histórias Bíblicas**, **👻 Terror & Sombrio**, **🕵️ Mistério & Histórias Reais**, **🧠 Autoajuda & Estoicismo** e **✨ Personalizado / Livre**.
  - Vídeos limpos sem marca d'água e com encerramento neutro (*"para mais histórias como essa"*), reutilizáveis em qualquer canal/plataforma.
- **Modo "Resumir História / Texto Livre":**
  - Cole qualquer conto, resumo de livro/filme, notícia ou roteiro base no Painel Web (ou via `--source-file` no terminal) para a IA adaptar em 6 cenas cinematográficas no tom do perfil ativo.
- **12 Imagens por Vídeo (`VISUAL_SHOTS_PER_SCENE=2`):**
  - Cada uma das 6 cenas de narração gera 2 enquadramentos determinísticos (plano aberto + close/reação) com `character_anchor` consistente entre cenas e crossfade suave. Pode alternar entre **12 imagens** ou **6 imagens** direto no painel.
- **Pipeline 100% Retomável (`state.json`):**
  - Roteiros, áudios + timings de palavra (`audio/scene_XX.json`), imagens válidas e `video_final.mp4` já prontos são reaproveitados automaticamente se o Colab ou o PC cair.
- **Fooocus no Google Colab (GPU T4 grátis) + Lote Semanal (`📦 Lote Semanal`):**
  - Notebook [`fooocus_colab_api.ipynb`](fooocus_colab_api.ipynb) com ambiente isolado **Python 3.10 (`uv`)**, `--always-high-vram --all-in-fp16`, túnel `trycloudflare.com` e auto-reinício do servidor.
  - Gere **7 a 14 vídeos inéditos de uma vez** (alternando vozes Antônio e Francisca) e já suba agendado nativamente no YouTube (`publishAt`).
- **5 Climas de Trilha Sonora Instrumental (100% livre de direitos autorais):**
  - `celestial` (orquestral/harpa), `terror` (drone grave frígio + batimento cardíaco + sinos sombrios), `tensao` (suspense investigativo), `calmo` (autoajuda/estoicismo) e `epico` — além de suporte a músicas próprias em `assets/music/<clima>/` ou `assets/music/`.
- **Publicação & Agendamento:**
  - **YouTube Shorts** (YouTube Data API v3 com agendamento nativo `publishAt`), **TikTok** (Content Posting API v2 com upload em bloco único até 64 MB + fluxo 1-clique para **TikTok Studio** + lista de vídeos pendentes) e **Kwai** (pacote `kwai_pronto.txt`).

---

## Estilos Visuais Disponíveis (`--style`)

| Chave | Estilo | Indicação |
| :--- | :--- | :--- |
| `3d` *(padrão)* | **3D Pixar / Disney** (`sai-3d-model`) | Histórias bíblicas, fábulas e narrativas virais |
| `3d_sombrio` | **3D Sombrio (Coraline / Tim Burton Dark)** | Terror psicológico, lendas urbanas e contos sombrios |
| `terror_gotico` | **Terror Gótico / Dark Fantasy** | Mansões, suspense sobrenatural e mistério obscuro |
| `noir` | **Cinema Noir / Thriller** | Casos reais, investigações e enigmas históricos |
| `ilustracao` | **Ilustração Pintada Dourada** | Storybook épico e narrativas clássicas |
| `realista` | **Cinema Realista 65mm** | Autoajuda, estoicismo e documentários cinematográficos |
| `pintura` | **Pintura a Óleo Épica** | Arte clássica dramática estilo Caravaggio/Rembrandt |

---

## Cascata de Imagens (Failover Automático)

Ordem configurável em `VISUAL_PROVIDER_ORDER`:
1. **`fooocus`** — Fooocus-API no Google Colab GPU T4 (`fooocus_colab_api.ipynb`, grátis e sem limite de créditos)
2. **`cloudflare`** — Cloudflare Workers AI (`@cf/black-forest-labs/flux-1-schnell`)
3. **`pollinations`** — Pollinations (`zimage` / `flux`)
4. **`google`** — Google AI (`gemini-3.1-flash-image` / `imagen`)
5. **`huggingface`** — Hugging Face Inference Providers (`FLUX.1-schnell`)

---

## Instalação Rápida (Windows / PowerShell)

```powershell
# 1. Criar ambiente virtual e instalar dependências
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt

# 2. Configurar chaves de API
Copy-Item .env.example .env
# Edite o .env e preencha ao menos GEMINI_API_KEY (https://aistudio.google.com/apikey)
```

---

## Como Usar

### 1. Painel Web Minimalista (Recomendado)
Dê duplo clique em **`CRIAR_VIDEO.bat`** (abre `http://127.0.0.1:8765`):
- Troque de canal no seletor do topo ou crie novos perfis na aba **⚙️ Canais & Contas**.
- Para gerar a semana inteira com **Fooocus no Colab**:
  1. Suba [`fooocus_colab_api.ipynb`](fooocus_colab_api.ipynb) no [Google Colab](https://colab.research.google.com) com **GPU T4**.
  2. Execute a Célula 1 e a Célula 2 e copie o link `https://xxxx.trycloudflare.com`.
  3. Na aba **🎬 Criar**, selecione **📦 Lote Semanal (Fooocus)**, cole o link, clique em **🔍 Testar** e depois em **📦 GERAR SEMANA + AGENDAR**.
- Depois abra a aba **📅 Postagens** para ver todos os vídeos prontos pendentes no TikTok e enviar via API ou agendar em 1 clique no **TikTok Studio**.

### 2. Piloto Automático em Segundo Plano
- **`PILOTO_AUTOMATICO.bat`**: mantém o agendador ativo em segundo plano para todos os perfis configurados.
- Guia detalhado de OAuth: [`GUIA_CONTAS_YOUTUBE_TIKTOK_KWAI.md`](GUIA_CONTAS_YOUTUBE_TIKTOK_KWAI.md).

### 3. Linha de Comando (CLI)

```powershell
# Gerar vídeo no perfil padrão (3D Pixar, 12 imagens)
.\.venv\Scripts\python.exe main.py "Davi e Golias" --style 3d

# Gerar vídeo em um perfil sombrio específico
.\.venv\Scripts\python.exe main.py --profile contos_sombrios --random

# Resumir uma história a partir de um arquivo .txt no clima de terror
.\.venv\Scripts\python.exe main.py "O Elevador das 3h14" --profile contos_sombrios --source-file historia.txt
```

---

## Testes Automatizados

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## Segurança (Arquivos Ignorados pelo Git)

O `.gitignore` garante que `.env`, `credentials/`, `output/`, `profiles/` e `.venv/` nunca sejam enviados ao repositório.
