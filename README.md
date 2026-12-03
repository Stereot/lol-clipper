# lol-clipper

**EN:** A clip studio for already-recorded League of Legends matches. It reads the in-game clock from the video with OCR, aligns it with the Riot API match timeline, and shows every kill, assist, fight and objective as markers on a timeline. You pick the moments; each clip is exported in a style preset (Hype, Clean, Cinematic, 16:9 compilation). A vision heuristic follows the fight by detecting champion health bars, and the post text (titles, caption, hashtags) comes from a provider chain: Anthropic API, then Claude Code, then a plain template. Python, ~6.5k lines, local web UI, ffmpeg. Sample data in `teste/` runs without a Riot key.

Key numbers: game-clock OCR from ~40 s to ~6 s (12 sampled instants); 88 moments / 26 clips from a real support match after fixing a score threshold that dropped 32 of 38 assists.

---

Estúdio de cortes para partidas de League of Legends **já gravadas** (sua partida, modo
espectador ou replay). O app acha **onde** estão os lances (API da Riot + relógio do jogo
lido no vídeo), mostra tudo numa linha do tempo e você escolhe os trechos. Cada trecho sai
com um **estilo de edição** (Hype, Limpo, Cinemático, Compilado 16:9) ou cru, para levar ao
CapCut. Nada é cortado sozinho e nada é postado.

## Como usar

Dois cliques em **`painel.bat`** (ou no atalho da área de trabalho): abre http://localhost:8777.

1. **Gravações**: arraste a gravação, escolha um arquivo em qualquer pasta, ou clique numa
   da pasta. Ela abre no **Estúdio** (a primeira vez leva uns 20 s preparando o vídeo).
2. **Buscar lances** (aba Lances): lê o relógio do jogo, acha a partida na Riot e marca na
   linha do tempo cada abate, assistência, luta (inclusive "aliado caiu" e "sobreviveu"),
   objetivo, estrutura e morte. Filtros por tipo.
3. **Trechos**: "Criar trechos dos lances visíveis" (agrupa lances próximos acima de uma nota),
   o **+** de um lance, ou **I**/**O** na linha do tempo e **Enter**. Arraste os blocos para
   mover/encurtar.
4. **Editar**: título, estilo e ajustes (ritmo, destaque, câmera, texto, áudio, transição).
   **Prévia do trecho** mostra o vídeo final 9:16 tocando com o estilo aplicado.
5. **Exportar**: o trecho, os selecionados, **Original (cru)** na resolução da gravação com
   todas as faixas de áudio, ou **Compilado 16:9** com todos juntos. Ficam em **Exportados**,
   onde também dá para escrever o post (títulos, legenda, hashtags).

Atalhos do Estúdio: **espaço** toca, **I/O** entrada/saída, **Enter** cria trecho, **Del**
remove, **L** marca o lance (câmera lenta/zoom/som caem nele), **P** alterna a prévia,
**← →** 1 s (Shift: 5 s), **, .** um quadro, **+ −** ou roda do mouse dão zoom, **Ctrl+Z/Y**.
Tudo é salvo sozinho (em `<saída>/projetos`).

### Estilos (presets)

| Estilo | O que faz |
|---|---|
| **Hype** | acelera o que é parado (1,75×) e pula trechos parados e silenciosos; câmera lenta 0,5× nos 2 maiores lances; zoom rápido + tremor + flash + som de impacto; câmera segue a luta; legenda palavra a palavra; música |
| **Limpo** | só o corte no layout, título discreto e legenda da fala (bom para o CapCut) |
| **Cinemático** | jogo inteiro sobre fundo desfocado, câmera lenta suave, zoom lento, fades, música baixa |
| **Compilado 16:9** | resolução original, acelera o parado, flash leve, rótulo da play no canto |

Qualquer ajuste vira só daquele trecho; "Salvar como preset" guarda o seu estilo.

- **Câmera que segue a luta**: acha as barras de vida dos campeões na tela (vermelho, azul,
  verde) e move o enquadramento vertical, suave e sem se afastar demais do centro.
- **Sons** de impacto e whoosh são gerados pelo próprio app (`lol_clipper/sons.py`).
- **Música**: ponha .mp3/.wav na pasta de músicas (Ajustes › Pastas). Ela abaixa quando você
  fala (precisa da faixa do microfone). A música é sua; o app não traz nenhuma.
- Vertical sai em **30 fps** por padrão (renderiza ~2× mais rápido; câmera lenta fica lisa
  numa gravação 60 fps). Ajustes › Estúdio troca para 60.

### Post

3 títulos, legenda e hashtags. Quem escreve (`[ia] provedor`): API da Anthropic se houver
chave; senão o **Claude Code do seu plano** (login uma vez: `& "<caminho do claude.exe>"` no
PowerShell e `/login`); senão um texto pronto sem IA.

### Disco

Cada gravação aberta no Estúdio ganha uma cópia que o navegador consegue tocar (MKV → MP4,
mesmo tamanho) em `<saída>/.cache/estudio`. Pode apagar essa pasta quando quiser: ela é
refeita ao abrir de novo.

As tarefas (preparar, buscar lances, exportar, post) rodam uma de cada vez e aparecem no
canto da tela. Para conferir pelo celular: `painel.bat --rede`.

## Linha de comando

**`cortar.bat`**
- Dois cliques: processa as gravações novas da pasta `gravacoes`.
- Arrastar vídeos para cima dele: processa só esses vídeos, estejam onde estiverem.

```
%USERPROFILE%\Videos\lol-clipper\
  gravacoes\                      onde o OBS salva as partidas (criada sozinha)
  cortes\<data>_<campeão>_<Vitoria|Derrota>\
    01_double_kill_25m16s.mp4
    02_roubou_o_barao_26m18s.mp4  +  02_roubou_o_barao_26m18s.srt
    cortes.json                   nota, horários e lances de cada corte
  riot\                           cache das partidas baixadas da API
  processados.json                gravações que já viraram cortes
```

Comandos (com `.venv\Scripts\python -m lol_clipper ...`):

| Comando | Para quê |
|---|---|
| `cortar` | processa as gravações novas da pasta |
| `cortar video.mkv` | processa um vídeo específico |
| `cortar video.mkv --todos` | lances de **todos** os jogadores (bom para espectador) |
| `cortar video.mkv --jogador "Amigo#BR1"` | foca em outra conta |
| `cortar video.mkv --partida BR1_123...` | replays e vídeos antigos, quando o horário não ajuda |
| `cortar video.mkv --sincronia "1:05=26:05"` | se o OCR não ler o relógio: no segundo 1:05 do vídeo o jogo marcava 26:05 |
| `cortar ... --todos-layouts` | gera cada corte nos 3 layouts para comparar |
| `cortar --refazer` | reprocessa gravações da pasta que já foram processadas |
| `partidas` | lista suas últimas partidas (com o ID para o `--partida`) |
| `verificar` | testa ffmpeg, OCR, GPU, a chave da Riot e as pastas |
| `painel` | abre o painel (`--porta`, `--rede`, `--sem-navegador`) |
| `testar-layout video --inicio 65 --duracao 20` | um trecho qualquer nos 3 layouts |

## Configuração

O padrão está em `config.example.toml` (comentado). No `config.toml` só vai o que muda:

```toml
[riot]
api_key = "RGAPI-..."                 # ou a variável de ambiente RIOT_API_KEY
contas = ["SeuNome#BR1", "Amigo#BR1"] # a sua primeiro; depois quem você assiste
```

Para gravar em outro disco (cada partida tem alguns GB), mude a pasta das gravações:
`[paths] recordings_dir = 'S:\Gravacoes\LoL'` (aspas simples por causa da `\`).

- **Chave da Riot:** entre em https://developer.riotgames.com com sua conta Riot e copie
  a *Development API Key*. Ela vence a cada 24 h. Partidas já baixadas ficam em cache e
  não precisam da chave de novo. Para não renovar todo dia, dá para pedir uma *Personal
  API Key* no mesmo site.
- **Foco dos cortes:** a primeira conta de `contas` que estiver na partida. Num vídeo de
  espectador de um amigo, ponha a conta dele em `contas` (ou use `--jogador` / `--todos`).
- **Roubos:** a API não diz qual objetivo foi roubado, só quantos cada jogador roubou.
  O programa marca como roubo os abates de objetivo dele com menos ajuda do time.

## Gravação (OBS)

- Saída > Gravação > Caminho: clique em **Procurar** e escolha `Videos\lol-clipper\gravacoes`.
- Saída > Gravação: **MKV**, faixas de áudio **1 e 2**, codificador **NVENC H.264**.
  Vídeo **1920×1080, 60 fps**.
- Propriedades avançadas de áudio: **mic nas faixas 1 e 2**, **áudio da área de trabalho
  só na 1**. A faixa 1 vai no corte; a faixa 2 (só voz) é a que o Whisper transcreve.
- **Não esconda o HUD**: o relógio do jogo é o que sincroniza os cortes.
- Gravações do NVIDIA App também servem, mas só têm uma faixa de áudio: os cortes saem
  só com o título do lance, sem legenda de fala.

## GPU

A legenda usa o faster-whisper `medium` na GPU (~1 GB de VRAM na GTX 1650) e o ffmpeg usa
`h264_nvenc`. Se a GPU falhar, os dois voltam sozinhos para a CPU (Whisper `small` +
`libx264`) e avisam no terminal.

## Testes sem o jogo e sem a chave

```
.venv\Scripts\python teste\gerar_teste.py                                   # recria o vídeo e a partida falsa
.venv\Scripts\python teste\testar_sem_api.py cortar --refazer               # API da Riot simulada
.venv\Scripts\python teste\testar_sem_api.py cortar --refazer --todos
```

O vídeo de teste tem o relógio do jogo desenhado no canto e uma fala em pt-BR aos 70 s.
A saída vai para `teste\saida\`.

Painel de teste (mexe só em `teste\saida`, nunca nos seus; a API da Riot é simulada pelos
arquivos de `teste\riot`, então "Buscar lances" funciona sem chave):

```
.venv\Scripts\python -m lol_clipper --config teste\config_teste.toml painel --porta 8778
```

## Instalação do zero

```
py -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12==9.*"
```

Também precisa do ffmpeg no PATH (`winget install Gyan.FFmpeg`).
