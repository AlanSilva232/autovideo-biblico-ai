# AutoVideo Bíblico AI — Histórias Bíblicas 9:16 com Cascata de IAs Gratuitas

Pipeline em Python que integra **múltiplas IAs gratuitas de alta qualidade** com **failover automático**: quando a cota gratuita de uma IA acaba, o script pula automaticamente para a próxima sem interromper o vídeo.

### Cascata de Imagens de Alta Qualidade (grátis)
1. **Google AI (`gemini-2.5-flash-image` / `Imagen`)** — qualidade de cinema usando `GEMINI_API_KEY` (a mesma chave do roteiro!).
2. **Cloudflare Workers AI (`FLUX.1-schnell`)** — **10.000 neurons grátis por dia**, super rápido e muito superior ao gerador antigo.
3. **Hugging Face (`FLUX.1-schnell` / `FLUX.1-dev`)** — créditos mensais gratuitos com ótima definição.
4. **Pollinations** — último recurso sem chave caso todas as anteriores acabem.

### Estilos Visuais (`--style`)
- `--style realista` — Cinema Bíblico Ultrarrealista (lente 65mm, luz dourada, planos épicos)
- `--style 3d` — Animação 3D estilo Pixar / DreamWorks (muito viral em canais bíblicos!)
- `--style pintura` — Pintura a Óleo Épica Dramática (claro-escuro estilo Caravaggio/Rembrandt)

---

## Como ativar as 3 IAs gratuitas (3 minutos)

1. Crie o arquivo `.env`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Preencha as chaves gratuitas no `.env`:
   - **Google AI Studio** (roteiro + imagens): https://aistudio.google.com/apikey → `GEMINI_API_KEY`
   - **Cloudflare Workers AI** (FLUX grátis diário): https://dash.cloudflare.com → *AI → Workers AI → Use REST API* → `CLOUDFLARE_ACCOUNT_ID` e `CLOUDFLARE_API_TOKEN`
   - **Hugging Face** (FLUX grátis): https://huggingface.co/settings/tokens *(marque "Make calls to Inference Providers")* → `HUGGINGFACE_API_KEY`

---

## Como usar

```powershell
# Estilo Cinema Realista (padrão)
.\.venv\Scripts\python.exe main.py "Moisés abrindo o Mar Vermelho" --style realista

# Estilo 3D Pixar / DreamWorks (super viral!)
.\.venv\Scripts\python.exe main.py "Daniel na cova dos leões" --style 3d

# Estilo Pintura Épica
.\.venv\Scripts\python.exe main.py "Jesus acalmando a tempestade no mar" --style pintura

# Sortear história bíblica automaticamente
.\.venv\Scripts\python.exe main.py --random --style 3d

# Forçar uma IA específica primeiro (com failover nas demais se acabar o limite)
.\.venv\Scripts\python.exe main.py "Davi e Golias" --visual cloudflare --style realista
```
