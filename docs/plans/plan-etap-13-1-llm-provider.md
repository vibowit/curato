# Plan implementacji: Etap 13.1 — Uniwersalny `LLMProvider` + Ustawienia AI w UI

## Cel

Pierwsza podfaza **Etapu 13 (Kierunek A: Uniwersalny kurator AI)** — umożliwienie uruchamiania Curato z lokalnymi modelami (**Ollama**, **LM Studio**, **vLLM**) oraz dowolnym API zgodnym ze standardem OpenAI (**OpenAI**, **OpenRouter**, **Groq**) przy użyciu wyłącznie wbudowanego `httpx` (zero nowych zależności), z lekkim panelem **"Ustawienia AI"** w UI oraz pełną kompatybilnością wsteczną dla obecnej konfiguracji `GEMINI_*`.

---

## Założenia i ustalone decyzje projektowe

1. **Zero nowych bibliotek:** Klient `OpenAICompatLLMClient` korzysta bezpośrednio z `httpx.AsyncClient` (już obecnego w projekcie), bez dodawania pakietu `openai`.
2. **Kompatybilność wsteczna:** Domyślna wartość `LLM_PROVIDER` to `"gemini"`. Istniejące instalacje używające wyłącznie `GEMINI_API_KEY` i `GEMINI_MODEL` działają bez żadnych zmian w `.env`.
3. **Lekki konfigurator "Ustawienia AI" w UI (`app_settings`):**
   - Ustawienia (`provider`, `base_url`, `model`, `timeout_seconds`, opcjonalnie `api_key`) mogą być zapisywane w istniejącej tabeli `app_settings` ([app/models/settings.py](file:///Users/vibowit/Projects/personal/movie-recommend/app/models/settings.py)) i nadpisują wartości startowe z `.env`.
   - Jeśli w bazie nie ma nadpisania, używane są zmienne z `.env`.
   - **Bezpieczeństwo klucza API:** W odpowiedziach API (`GET /api/v1/settings/llm`) nigdy nie zwracamy jawnego klucza — wyłącznie flagę `has_api_key: bool` i maskę (np. `••••1234`). Klucz jest też maskowany w logach (`app/core/logging.py`).
4. **Obsługa Ollama bez klucza API:** Dla lokalnych adresów (`localhost`, `127.0.0.1`, `host.docker.internal`, `ollama`) `LLM_API_KEY` może pozostać pusty — klient nie wysyła pustego nagłówka `Authorization` i nie rzuca `AuthRequiredException`. Dla zdalnych endpointów brak klucza skutkuje `AuthRequiredException`.
5. **Oddzielne domyślne limity dla chmury i modeli lokalnych:**
   - **`gemini`:** zachowuje tryb *fail-fast* (`timeout = 15s`, paczka kandydatów `10–12`).
   - **`openai_compat`:** wyższy domyślny timeout (`60s`, konfigurowalny w UI/env) oraz mniejsza paczka kandydatów (`6`), aby bezpiecznie mieścić się w domyślnym oknie kontekstu (`num_ctx`) lokalnych modeli Ollama i nie wpadać w fałszywy fallback.
6. **Dwustopniowa diagnostyka w UI:**
   - Pobranie listy dostępnych modeli z `GET {base_url}/models` do listy rozwijanej (zero tokenów, z możliwością ręcznego wpisania nazwy modelu).
   - Przycisk **"Testuj połączenie"** wykonujący lekki ping JSON (`chat/completions` / `generate_structured`) na wybranym modelu, weryfikujący realną zdolność zwrócenia poprawnego JSON-a.
7. **Normalizacja `base_url` i odporne parsowanie JSON:**
   - Automatyczne usuwanie końcowych `/` i dopisywanie `/v1`, jeśli użytkownik poda sam host (np. `http://localhost:11434` -> `http://localhost:11434/v1`), przy zachowaniu jawnych ścieżek (np. `https://openrouter.ai/api/v1`).
   - Wyciąganie poprawnego obiektu JSON nawet wtedy, gdy mniejszy model lokalny otoczy go blokiem markdown lub tekstem wstępnym.

---

## Zakres zmian

### 1. Konfiguracja i bezpieczeństwo logów

- **`app/core/config.py`**:
  Dodanie ustawień uniwersalnego providera LLM z zachowaniem dotychczasowych pól `GEMINI_API_KEY` i `GEMINI_MODEL`:
  ```python
  # LLM Provider Configuration
  LLM_PROVIDER: str = "gemini"  # "gemini" | "openai_compat"
  LLM_BASE_URL: str | None = None
  LLM_API_KEY: SecretStr | None = None
  LLM_MODEL: str | None = None
  LLM_TIMEOUT_SECONDS: float | None = None  # None -> 15s dla gemini, 60s dla openai_compat

  # Legacy / Gemini-specific defaults
  GEMINI_API_KEY: SecretStr | None = None
  GEMINI_MODEL: str | None = None
  ```
- **`app/core/logging.py`**:
  Dodanie `settings.LLM_API_KEY` oraz dynamicznie wczytanego klucza z `app_settings` do listy sekretów maskowanych w logach.

### 2. Warstwa integracji LLM (`app/integrations/llm/`)

- **`app/integrations/llm/utils.py`** *(NOWY)*:
  - `clean_json_text(text: str) -> str` i `parse_structured_json(text: str) -> Dict[str, Any]` (obsługa bloków markdown oraz tekstu przed/po obiekcie JSON).
  - `normalize_openai_base_url(base_url: str) -> str`.
- **`app/integrations/llm/gemini.py`**:
  Delegacja `_clean_json_text` do wspólnego helpera z `app/integrations/llm/utils.py`.
- **`app/integrations/llm/openai_compat.py`** *(NOWY)*:
  Klasa `OpenAICompatLLMClient` implementująca protokół `LLMProvider`:
  - `provider_name` -> `"openai_compat"`, `model_name` -> skonfigurowany model (np. `llama3.1:8b`, `gpt-4o-mini`).
  - `generate_structured(prompt, system_instruction)` wysyłające `POST {base_url}/chat/completions` z `messages`, `temperature: 0.2`, `response_format: {"type": "json_object"}`.
  - Jednorazowy retry bez `response_format`, jeśli lokalny backend odrzuci to pole błędem `400`.
  - `list_models()` odpytujące `GET {base_url}/models` (zwraca posortowaną listę ID modeli).
  - `test_connection()` wykonujące lekki ping JSON.
- **`app/integrations/llm/factory.py`** *(NOWY)*:
  - Funkcja `create_llm_provider(db: Optional[Session] = None) -> LLMProvider` łącząca konfigurację z `app_settings` (jeśli dostępna) oraz `.env` (`settings`), zwracająca `GeminiLLMClient` lub `OpenAICompatLLMClient` wraz z odpowiednim domyślnym timeoutem (`15s` vs `60s`).
  - **Granice krótkich sesji ORM:** `create_llm_provider(db=...)` musi odczytać rekord `AppSetting` i zmapować go na prosty obiekt konfiguracyjny (DTO / stringi) **wewnątrz** otwartej sesji, zanim wystartują asynchroniczne wywołania sieciowe (ochrona przed `DetachedInstanceError` w zadaniach w tle `RecommendationService`).
  - Funkcja `get_llm_batch_size(provider: LLMProvider) -> int` zwracająca `12` dla `gemini` i `6` dla `openai_compat`.

### 3. Serwis ustawień i endpointy API (`app/services/settings.py`, `app/api/v1/settings.py`)

- **`app/services/settings.py`** *(NOWY)*:
  Odczyt i zapis konfiguracji LLM w `app_settings` (klucz `llm_config`), maskowanie klucza API w DTO, bezpieczne łączenie z `.env`.
- **`app/schemas/settings.py`** *(NOWY)* — **jawny kontrakt JSON dla backendu i `frontend/app.js`**:
  - `LLMSettingsRead`: `provider` (`"gemini" | "openai_compat"`), `base_url` (`str | None`), `model` (`str | None`), `timeout_seconds` (`float`), `effective_timeout_seconds` (`float`), `has_api_key` (`bool`), `api_key_masked` (`str | None`), `source` (`"database" | "env"`).
  - `LLMSettingsUpdate`: `provider`, `base_url`, `model`, `timeout_seconds`, opcjonalne `api_key` (`str | None` — `None` lub pusty string nie nadpisuje istniejącego klucza, chyba że przekazano `clear_api_key: bool = False`).
  - `LLMModelsResponse`: `provider` (`str`), `models` (`list[str]`).
  - `LLMTestResult`: `ok` (`bool`), `provider` (`str`), `model` (`str`), `latency_ms` (`int`), `message` (`str`).
- **`app/api/v1/settings.py`** *(NOWY)* i rejestracja w `app/api/router.py`:
  - `GET /api/v1/settings/llm` — aktualna konfiguracja (`LLMSettingsRead`).
  - `PUT /api/v1/settings/llm` — zapis konfiguracji w `app_settings` (`LLMSettingsRead`).
  - `GET /api/v1/settings/llm/models` — pobranie listy modeli z `/v1/models` lub listy modeli Gemini (`LLMModelsResponse`, przyjmuje opcjonalne query params `provider`, `base_url` do podglądu przed zapisem).
  - `POST /api/v1/settings/llm/test` — dwustopniowy test połączenia na przekazanej (lub zapisanej) konfiguracji: lekki ping JSON na wybranym modelu (`LLMTestResult`).

### 4. Podpięcie fabryki i rozmiaru paczki w serwisach

- **`app/services/taste.py`**:
  Inicjalizacja `create_llm_provider(db=db)` (parametr `llm_provider` w `__init__` pozostaje dla testów).
- **`app/services/recommendations.py`**:
  Inicjalizacja `create_llm_provider(db=self.db)` oraz użycie `get_llm_batch_size(self.llm_provider)` w `SemanticScorer`.

### 5. Lekki panel "Ustawienia AI" w Frontendzie (`frontend/`, `locales/`)

> **Wymagania UI (`frontend/AGENTS.md`):** czysty HTML/CSS/Vanilla JS (zero bibliotek zewnętrznych), motyw *Obsidian & Electric Indigo*, **wyłącznie monochromatyczne ikony SVG inline** (zero kolorowych emoji na przyciskach/nagłówkach/toastach), kompaktowy `header` (64px desktop / 56px mobile z menu hamburgerowym, główne CTA `+ Nowa Edycja` skrajnie po prawej) oraz obowiązkowy `AbortController` z timeoutem dla każdego `fetch`.

- **`frontend/index.html`**, **`frontend/app.js`**, **`frontend/styles.css`**:
  - Monochromatyczna ikona SVG ustawień AI w pasku nawigacji (oraz w menu mobilnym) otwierająca modal **"Ustawienia AI"**.
  - Pola powiązane z kontraktem `LLMSettingsRead` / `LLMSettingsUpdate`: Provider (`gemini` / `openai_compat`), Base URL (placeholder `http://localhost:11434/v1`), API Key (pole `password` + wskaźnik `has_api_key` / `api_key_masked`), Model (select z przycisku *"Pobierz modele"* + pole tekstowe), Timeout (`timeout_seconds`).
  - Przyciski **"Testuj połączenie"** (z `AbortController`, wyświetlający `LLMTestResult`) oraz **"Zapisz"**.
- **`locales/pl.json`**, **`locales/en.json`**:
  Tłumaczenia dla wszystkich etykiet i komunikatów modalu ustawień AI (z zachowaniem pełnego parytetu kluczy między `pl.json` i `en.json` dla testów i18n, np. `test_language_api.py`).

### 6. Dokumentacja konfiguracji

- **`.env.example`** oraz **`README.md`**:
  Przykłady konfiguracji `LLM_PROVIDER=openai_compat` (Ollama lokalna i OpenAI/OpenRouter) oraz opis tabeli zmiennych.

### 7. Testy

- **`tests/test_openai_compat_llm.py`** *(NOWY)* z użyciem wyłącznie `httpx.MockTransport`:
  - Parsowanie JSON (z blokami markdown i tekstem wokół JSON).
  - Lokalne Ollama bez `LLM_API_KEY` (brak nagłówka `Authorization`) vs wymagany klucz dla zdalnego API.
  - Normalizacja `base_url` (`http://localhost:11434` -> `.../v1/chat/completions`).
  - Fallback przy `400` dla nieobsługiwanego `response_format` (retry bez tego pola).
  - Mapowanie `401/403`, `429`, `500`, timeoutów i błędnego JSON-a na wyjątki domenowe.
  - Testy `create_llm_provider()` i `get_llm_batch_size()` (`12` vs `6`).
- **`tests/test_llm_settings_api.py`** *(NOWY)*:
  - Testy `GET/PUT /api/v1/settings/llm` na realnej bazie testowej SQLite (weryfikacja maskowania klucza API — nigdy jawny klucz w odpowiedzi!).
  - Testy `GET /api/v1/settings/llm/models` i `POST /api/v1/settings/llm/test` z `httpx.MockTransport`.

---

## Weryfikacja

```bash
ruff check app tests
pytest
```
