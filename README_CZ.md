# M5Stack Fire – hlasový asistent

Zařízení nahrává hlas a přehrává odpověď. Zpracování běží na připojeném PC:
**mikrofon → Groq přepis → vyhledání dokumentů → Ollama/NVIDIA → edge-tts → reproduktor**.
M5Stack sám AI modely nespouští; propojení je USB/sériová linka, 921600 baud.

## Kde co je

| Soubor / adresář | Účel |
| --- | --- |
| `src/main.cpp` | Firmware: mikrofon, VAD, tlačítka, displej, LED, reproduktor |
| `platformio.ini` | PlatformIO konfigurace pro M5Stack Fire |
| `pc_gateway/main.py` | Python gateway: přepis, LLM, TTS a sériová komunikace |
| `pc_gateway/rag_engine.py` | Hybridní vyhledávání Chroma + BM25 |
| `pc_gateway/documents/Educanet/` | Znalostní báze: Markdown a PDF školy |
| `pc_gateway/.env` | Místní nastavení a API klíče; Git jej ignoruje |
| `pc_gateway/.env.example` | Vzor nastavení |
| `pc_gateway/.venv/` | Izolované Python prostředí |
| `pc_gateway/doctor.py` | Kontrola nastavení bez otevření portu a bez AI požadavků |
| `pc_gateway/cloud_check.py` | Seznam cloudových modelů / krátký test NVIDIA API |
| `setup.sh`, `start.sh` | Příprava a spuštění na Linuxu/macOS |
| `tests/` | Offline regresní testy gateway a RAG |
| `test_audio.py` | Skutečná FFmpeg konverze syntetického tónu bez zařízení |

## Příprava na tomto počítači

Z kořene projektu spusť:

```bash
./setup.sh
```

Vyžaduje [uv](https://docs.astral.sh/uv/getting-started/installation/) a přístup
k internetu. Vytvoří Python 3.12 v `.tools/python/`, prostředí `pc_gateway/.venv/`,
nainstaluje knihovny s CPU variantou PyTorch a zkopíruje vzor do `.env`, pokud
soubor ještě neexistuje. Existující nastavení zachová. Samostatně musí být
nainstalovaný **FFmpeg**; tady už je v PATH.

Otevři `pc_gateway/.env` a nastav:

- `GROQ_API_KEY`: nutný vždy pro přepis řeči, získáš v [Groq Console](https://console.groq.com/).
- `SERIAL_PORT`: cesta zařízení po připojení, např. `/dev/ttyUSB0` nebo
  `/dev/serial/by-id/...`; na Windows např. `COM3`.
- `LLM_MODE=cloud`: výchozí nastavení používá NVIDIA; v tomto režimu je
  `NVIDIA_API_KEY` nutný. Klíč získáš v [NVIDIA Build](https://build.nvidia.com/).
  Ollama ani lokální LLM model nejsou potřeba.
  Výchozí LLM je `nvidia/nemotron-3.5-lightning-30b-a3b` s vypnutým rozvažováním
  pro přímé hlasové odpovědi. Malý embedding model pro RAG běží na PC.
- `LLM_MODE=local`: volitelně používá Ollama, standardně `qwen3:8b`. Připrav běžící
  Ollama server a model (`ollama pull qwen3:8b`). `NVIDIA_API_KEY` je volitelný
  pro záložní cloudové odpovědi.

Modely a adresu Ollama lze změnit přes `LLM_LOCAL_MODEL`, `LLM_CLOUD_MODEL`
a `OLLAMA_HOST`; příklady jsou v `.env.example`. Proměnné shellu mají přednost
před `.env`. Ani v lokálním LLM režimu není celý asistent offline: STT používá
Groq a TTS službu edge-tts.

```bash
./start.sh --check
# Volitelně ověř i dostupnost Ollama a nainstalovaný model:
./start.sh --check --check-ollama
```

Bez připojeného M5Stacku nebo klíčů kontrola vypíše, co zbývá doplnit, a skončí
s nenulovým návratovým kódem. Neotevírá sériový port ani nevolá STT/LLM/TTS.
Volba `--check-ollama` pouze čte seznam modelů nakonfigurovaného serveru.

Pokud NVIDIA vrací chybu 410, nastavený model už není dostupný. Vyber aktuální
model přes `LLM_CLOUD_MODEL` a restartuj gateway. Dostupnost lze ověřit:

```bash
# Čtení seznamu modelů přes NVIDIA API:
pc_gateway/.venv/bin/python -B pc_gateway/cloud_check.py
# Jeden krátký textový test přes NVIDIA API:
pc_gateway/.venv/bin/python -B pc_gateway/cloud_check.py --model nvidia/nemotron-3.5-lightning-30b-a3b
```

Samotná přítomnost v seznamu není zárukou dostupnosti pro účet;
krátký textový test ověří skutečné volání. Původní `meta/llama-3.3-70b-instruct`
při obnově projektu vracel 410 (konec podpory 26. 8. 2026).

## Firmware a připojení zařízení

Projekt používá PlatformIO. Na tomto počítači je CLI na
`/home/Fox/.platformio/penv/bin/pio`; pokud máš `pio` v PATH, použij jej přímo.

```bash
# Sestavení bez zařízení:
/home/Fox/.platformio/penv/bin/pio run -e m5stack-fire
# Seznam portů po připojení:
/home/Fox/.platformio/penv/bin/pio device list
# Nahrání firmware do připojeného zařízení:
/home/Fox/.platformio/penv/bin/pio run -e m5stack-fire -t upload
```

Vybraný port zapiš do `.env`. Pokud automatický výběr upload portu nefunguje,
přidej `--upload-port /dev/ttyUSB0` s vlastní cestou. Při provozu gateway
zavři PlatformIO Serial Monitor, aby port nepoužívaly dva programy současně.
Pokud systém odmítá přístup k portu, zkontroluj skupinu zařízení a svoje členství;
nezapínej gateway přes sudo.

## Spuštění

```bash
./start.sh
```

Nejprve projde místní kontrola, pak se načtou AI služby a znalostní báze.
První start RAG může stáhnout multilingual MiniLM model z Hugging Face,
zpracovat PDF a vytvořit `pc_gateway/splits_cache_v2.json` a `pc_gateway/chroma_db/`.
Může proto trvat déle. Další nezměněný start využije index. Ručně nastavené
`HF_HUB_OFFLINE` / `TRANSFORMERS_OFFLINE` se respektují; bez staženého modelu
je pro první start nepoužívej.

Po změně dokumentů se vytvoří nový odpovídající index; staré kolekce a původní
pickle cache zůstávají zachované. Generovaná data se necommitují. Dokumenty
obsahují i školní rok 2025/26; jejich aktuálnost ověř před používáním pro nový rok.

Alternativně lze gateway spustit přímo:

```bash
pc_gateway/.venv/bin/python -B pc_gateway/main.py
```

Cesty k `.env`, dokumentům i indexu se nyní odvozují od umístění Python souborů,
nikoli od aktuálního adresáře terminálu. Ukončení: `Ctrl+C`.

Pro jedno zařízení spouštěj jen jednu gateway. Před novým spuštěním nebo uploadem
ukonči původní gateway přes `Ctrl+C` a zavři sériový monitor. Dvě čtečky mohou
rozdělit jednu nahrávku a způsobit `Incomplete AUDIO frame`. Nová gateway na POSIX
zamyká kanonickou cestu portu před načtením služeb a otevírá port exkluzivně;
druhá instance skončí s vysvětlením. Již běžící starší proces tuto ochranu
získá až po restartu.

Pokud se přehrávání zastaví, gateway nyní rozlišuje skutečné zrušení tlačítkem C
od chyby zařízení. `Device error: RX_IDLE_TIMEOUT` / `RX_FRAME_TIMEOUT` znamená
neúplný příjem PCM a obsahuje `received/expected`; `SPEAKER_START_FAILED` nebo
`SPEAKER_REJECTED` označuje selhání přehrávače. Tyto důvody vyžadují také aktuální
firmware, stará verze pro ně posílala stejnou zprávu jako při stisku C.

Na zařízení zahájí tlačítko **A** nahrávání; **B** během nahrávání poslech
ukončí a odešle nahrávku ke zpracování, krátké **C** požadavek zruší.
Podržení **C** přes 5 sekund v klidovém stavu otevře menu. V menu **A**
přepíná položky, **B** mění hlasitost/DND a **C** menu zavře.

### Test Bluetooth s EV3

Na EV3 zapni Bluetooth a viditelnost. V tajném menu vyber **Bluetooth EV3**
tlačítkem A a otevři tlačítkem B. Automaticky proběhne přibližně desetisekundové
vyhledávání Bluetooth Classic. Tlačítkem A vyber zařízení podle názvu a adresy,
B zahájí SPP spojení a C se vrátí do menu. Při párování potvrď na EV3 PIN 1234.
Zpráva „SPP spojeno“ potvrzuje spojení, nikoli zatím ovládání nebo odpověď EV3.
Pro nové vyhledání se vrať tlačítkem C a položku Bluetooth znovu otevři.
Během vyhledávání a připojování počkej na dokončení operace. Seznam obsahuje
nejvýše osm nalezených zařízení a nastavení se po restartu neukládá.

### Základní hlasové řízení EV3

Spusť aktuální PC gateway a připoj EV3 přes Bluetooth v menu. Při zahájení
nahrávání tlačítkem A se podle stavu spojení vybere režim řízení EV3; bez
spojení zůstává běžný asistent. Zatím se nenaslouchá nepřetržitě. Vyslov celý
příkaz: „jeď dopředu“, „jeď dozadu“ / „couvej“, „otoč se doleva“, „otoč se
doprava“ nebo „zastav“. Neznámé příkazy robot neprovede.

Motorové porty A a B jsou pravá strana, C a D levá; zadní motory B a D mají
obrácený směr proti předním A a C. Pohyb používá výkon 100 %
na jednu sekundu a EV3 po něm samo zabrzdí; příkaz „zastav“ brzdí všechny čtyři
motory. První zkoušku proveď se zvednutými koly a ověř směr každého motoru:
podle montáže může být nutné jeho směr obrátit. Zpráva „PŘÍKAZ ODESLÁN“ potvrzuje
pouze odeslání, nikoli vykonání. Při výpadku spojení se pohyb neodesílá.

## Ověření bez hardwaru

```bash
pc_gateway/.venv/bin/python -B -m unittest discover -s tests -v
pc_gateway/.venv/bin/python -B test_audio.py
python3 -B tests/firmware/test_audio_frames.py  # vyžaduje g++
```

Testy používají náhrady API, modelů a sériového portu. Ověřují chyby, rušení,
audio framing a konzistenci RAG; nejsou důkazem funkčního mikrofonu, reproduktoru
nebo živých služeb. `test_audio.py` navíc ověří skutečný FFmpeg filtr gateway
na syntetickém tónu: 1 sekunda, mono PCM s16le, 16000 Hz, 32000 bajtů.
