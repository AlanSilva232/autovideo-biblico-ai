# Guia Rápido: Conectar YouTube, TikTok e Kwai (100% Oficial)

Siga os passos abaixo uma única vez. Depois disso, o **Piloto Automático** gera e agenda/posta sozinho todos os dias!

---

## 1. YouTube Shorts (100% Grátis + Agendamento Nativo!)

O YouTube é o mais completo: quando o vídeo fica pronto antes da hora agendada, o nosso sistema já envia para o YouTube com `publishAt` — ou seja, **mesmo se você desligar o PC depois**, o YouTube publica automaticamente no horário exato!

1. Acesse https://console.cloud.google.com/ e crie um projeto (ex: `AutoVideo Biblico`).
2. No menu esquerdo: **APIs e Serviços → Biblioteca** → pesquise **YouTube Data API v3** → clique em **Ativar**.
3. Vá em **APIs e Serviços → Tela de permissão OAuth** (ou *Google Auth Platform → Público-alvo*):
   - Tipo: **Externo** → preencha o nome do app e seu e-mail.
   - Em **Usuários de teste**, adicione o e-mail da sua conta Google/YouTube!
4. Vá em **Credenciais → + Criar credenciais → ID do cliente OAuth**:
   - Tipo de aplicativo: **App para computador (Desktop app)**.
   - Clique em **Fazer download do JSON**.
5. Renomeie esse arquivo para **`youtube_client_secret.json`** e coloque dentro da pasta **`credentials/`** do projeto (`credentials/youtube_client_secret.json`).
6. Abra o **`CRIAR_VIDEO.bat`** → aba **🔗 Contas Conectadas** → clique em **🔗 Conectar YouTube** e autorize sua conta. Pronto!

---

## 2. TikTok (Content Posting API v2 Oficial)

1. Acesse https://developers.tiktok.com/ e faça login com sua conta TikTok.
2. Clique em **Manage apps → Connect an app** (crie um app, ex: `AutoVideo Biblico`).
3. Em **Add products**, adicione:
   - **Login Kit**
   - **Content Posting API**
4. Em **Login Kit → Web → Redirect URI**, adicione exatamente (o TikTok não aceita `localhost`):
   ```
   https://example.com/oauth/tiktok/callback
   ```
5. Em **Sandbox → Target users**, adicione sua conta do TikTok.
6. Copie o **Client Key** e o **Client Secret** do **Sandbox** e cole no seu arquivo `.env`:
   ```env
   TIKTOK_CLIENT_KEY=seu_client_key
   TIKTOK_CLIENT_SECRET=seu_client_secret
   TIKTOK_REDIRECT_URI=https://example.com/oauth/tiktok/callback
   TIKTOK_PUBLISH_MODE=inbox
   ```
7. Reabra o **`CRIAR_VIDEO.bat`** → aba **🔗 Contas Conectadas** → clique em **🔗 1. Abrir Login TikTok** → autorize → copie a URL que abrir no navegador (`https://example.com/oauth/tiktok/callback?code=...`) → cole no campo **2.** e clique em **✅ Concluir Conexão TikTok**! *(Só precisa fazer isso 1 vez — depois renova sozinho.)*

> **Nota sobre o TikTok:** Enquanto o app estiver em modo *Sandbox / Não auditado*, mantenha `TIKTOK_PUBLISH_MODE=inbox` — o vídeo vai automaticamente para a Caixa de Entrada/Rascunhos do app TikTok no seu celular na hora agendada (basta 1 toque na notificação para publicar). Se futuramente aprovar a auditoria do app no portal do TikTok, mude para `TIKTOK_PUBLISH_MODE=direct` e `TIKTOK_PRIVACY_LEVEL=PUBLIC_TO_EVERYONE`.

---

## 3. Kwai (Pacote 1-Clique)

O Kwai não libera API pública de upload para criadores independentes no Brasil. Por isso:
- Sempre que um vídeo é agendado com **Kwai** marcado, o sistema cria automaticamente `kwai_pronto.txt` com título, descrição e hashtags na pasta do vídeo.
- No painel **`CRIAR_VIDEO.bat`**, basta clicar em **📋 Copiar p/ Kwai** — ele copia toda a legenda, abre a pasta do vídeo e abre o **Kwai Studio** (`https://studio.kwai.com/`) para você arrastar o MP4 e colar em 10 segundos.

---

## 4. Como deixar no Piloto Automático Diário (ex: 12:00 e 19:00)

1. Abra **`CRIAR_VIDEO.bat`** → aba **📅 Agenda & Piloto Automático**.
2. Ligue o interruptor **Piloto Automático**, defina seus horários (ex: `12:00, 19:00`), escolha as plataformas e clique em **💾 SALVAR PILOTO AUTOMÁTICO**.
3. *(Opcional)* Execute **`INSTALAR_INICIO_WINDOWS.bat`** para o piloto automático iniciar minimizado toda vez que você ligar o PC (sem precisar abrir o navegador!).
