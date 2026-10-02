# Stav obnovy projektu — 2. 10. 2026

## Prostředí a spuštění

- `./setup.sh` připravuje Python 3.12 a `pc_gateway/.venv` s CPU PyTorch.
- `./start.sh --check` ověří prostředí; `./start.sh` spustí gateway.
- Používáme cloudové LLM, `LLM_MODE=cloud`, bez Ollama. Oba API klíče jsou
  vyplněné v ignorovaném `pc_gateway/.env`; jejich hodnoty nevypisovat.
- NVIDIA model `nvidia/nemotron-3.5-lightning-30b-a3b` s vypnutým thinking
  prošel živým českým textovým testem. Původní Llama model vracel HTTP 410.
- M5Stack Fire je připojený na `/dev/ttyACM0`, komunikace 921600 baud.

## Opravy a ověření

- Firmware s odděleným PSRAM příjmovým bufferem, kontrolou délek rámců,
  přesným 16kHz časovačem a bezpečným předáváním PCM přehrávači byl sestaven
  a nahrán do fyzického zařízení. Následující změny vyžadují nový upload.
- Gateway má řízený startup bez vedlejších účinků importu, časové limity,
  rušení vzdálených operací, cleanup a obnovu po neúplném rámci.
- RAG vytvořil skutečný index 1993 chunků z 23 Markdownů a 41 PDF.
  JSON cache a obsahově verzované Chroma kolekce drží BM25 a vektory konzistentní.
- Skutečný offline smoke loaderů, Chroma, BM25 a async retrievalu prošel;
  použil deterministické náhradní embeddings. Živý startup použil MiniLM.
- FFmpeg konverze syntetického tónu a nativní testy audio helperů prošly.

## Aktuální diagnostika a další práce

- Chybu `Incomplete AUDIO frame` doprovázely dvě gateway na stejném portu.
  Instanci spuštěnou agentem jsme ukončili; uživatelská instance zůstala běžet.
  Další hlasová otázka už prošla přepisem i generováním odpovědi.
- Nový kód brání souběhu gateway zámkem kanonické cesty portu před načtením
  služeb a používá POSIX exclusive serial open. Starou gateway je nutné
  ukončit přes Ctrl+C a znovu spustit, aby novou ochranu používala.
- Uživatel hlásil `Conversation cancelled by user` ihned při Speaking bez
  stisku tlačítka. Firmware používal CANCEL i pro automatické chyby.
  Nový firmware hlásí `CMD:ERROR:<reason>` s počty bajtů při timeoutu;
  gateway zachová přepis a zobrazí důvod. Cíl `SPEAKER_START_FAILED`,
  `SPEAKER_REJECTED` odlišuje start a předání přehrávači.
- Příjem PCM nyní čte UART po blocích a pozastavuje LCD/LED animace během
  přenosu. Konkrétní příčina posledního fyzického selhání zatím není prokázaná;
  další hlasový test ověří změnu nebo poskytne přesný důvod.
- Aktuální validace: 49 Python testů a 9 nativních C++ scénářů prošlo;
  build úspěšný (954237 B flash). Upload do `/dev/ttyACM0` úspěšný, hash
  ověřený a zařízení resetované. Čekáme na hlasový test po `./start.sh`.
- Celou slyšitelnou odpověď po přepnutí modelu zatím uživatel nepotvrdil.
- Nespouštět další gateway ani sériový monitor, když port používá uživatelská
  gateway. Před uploadem musí být port uvolněný.

## Pracovní pravidla

- Zachovat předchozí uživatelskou úpravu `.vscode/extensions.json`.
- `AGENTS.md`, `.env`, virtuální prostředí a generované RAG soubory jsou ignorované.
- USB, hostitelské procesy, síť a zápis do `~/.platformio` mohou vyžadovat
  spuštění mimo sandbox; žádné výsledky ze simulace nevydávat za test zařízení.
