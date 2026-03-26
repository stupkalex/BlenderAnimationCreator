# Animation Pipeline

Мультиагентная система автоматической генерации 3D-анимаций упражнений на основе Écorché-рига в Blender. Управляется через веб-дашборд.

---

## Что делает система

Принимает название упражнения → генерирует анимацию в Blender → экспортирует FBX для Unity.

Полный цикл без участия человека:

```
Упражнение + вариант
    ↓
Trainer (Opus) пишет Exercise Specification
    ↓
Poser (Sonnet) строит позы через Rig Library
    ↓
PoseVerifier (Python) проверяет числовые constraints
    ↓
Render 4 видов → Trainer (Opus) ревьюит визуально
    ↓
Animator — dense keyframing на каждом фрейме
    ↓
AnimationVerifier → Final Trainer review
    ↓
FBX export (персонаж + инвентарь)
    ↓
Experience Extractor — извлекает принципы в skill-файлы
```

---

## Требования

### Python

- **Python 3.11+**
- Зависимости из `requirements.txt`:

```
fastapi>=0.115.0
uvicorn[standard]>=0.30.0
websockets>=12.0
anthropic>=0.40.0
pyyaml>=6.0
python-multipart>=0.0.9
aiofiles>=24.0
```

### Blender

- **Blender 4.x** (headless, без GUI)
- Доступен в `PATH` как `blender`, либо указан полный путь в настройках
- `.blend` файл с Écorché-ригом (`Armature_Ecorche` должен присутствовать в сцене)

### Anthropic API

- **API ключ** с доступом к моделям:
  - `claude-opus-4-6` — Trainer (spec writing, review, experience extraction)
  - `claude-sonnet-4-6` — Poser (построение поз)
  - `claude-haiku-4-5-20251001` — Pre-screen (быстрая визуальная проверка)

### Node.js (только для разработки фронтенда)

- **Node.js 18+** — только если нужно пересобрать React SPA
- Фронтенд уже собран в `client_dist/` и раздаётся сервером

---

## Установка

### 1. Клонировать репозиторий

```bash
git clone <repo-url>
cd AnimationPipeline
```

### 2. Создать виртуальное окружение и установить зависимости

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate

# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

### 3. Настроить сервер через веб-интерфейс

Запустить сервер и открыть браузер:

```bash
python server.py
```

Перейти в **Settings** и заполнить:

| Поле | Описание |
|------|----------|
| API Key | Ключ Anthropic (`sk-ant-…`) |
| .blend File Path | Абсолютный путь к файлу с ригом |
| Blender Executable | `blender` (если в PATH) или полный путь |
| Max parallel jobs | Количество одновременных jobs (default: 2) |

Нажать **Test** рядом с API-ключом — убедиться, что ключ валиден.
Нажать **Detect** рядом с Blender — автоматически найдёт Blender на машине.

---

## Запуск

### Локально (всё на одной машине)

```bash
python server.py
```

Открыть: `http://localhost:8000`

### Из сети (сервер + ноутбук)

```bash
python server.py --host 0.0.0.0 --port 8000
```

Открыть: `http://<ip-сервера>:8000`

### С автоперезагрузкой (разработка)

```bash
python server.py --reload
```

---

## Веб-дашборд

### Job Dashboard

Главная страница. Показывает все jobs с фильтрами по статусу.

- **New Animation** — создать новый job
- Карточка job показывает: статус, текущую стадию пайплайна, итерацию, токены, стоимость, прогресс-бар
- Клик на карточку → детальный вид
- Обновляется в реальном времени через WebSocket

### Детальный вид Job

Три вкладки:

**Pipeline** — визуальный stepper всех стадий:
```
INIT → SPEC_WRITING → POSING → VERIFYING → RENDERING →
REVIEWING → ANIMATING → ANIM_VERIFYING → FINAL_REVIEW →
EXPORTING → DONE
```
Текущая стадия подсвечена, завершённые отмечены галочкой.

**Log** — полный лог событий в хронологическом порядке. Цветовая кодировка по типу события:
- Синий — смена статуса
- Жёлтый — результат верификации
- Зелёный — рендер готов
- Фиолетовый — ответ агента

**Renders** — сетка 2×2 из рендеров по каждой итерации (side, front, top, detail). Клик — lightbox.

После успешного завершения появляются кнопки **Download** для FBX и JSON.

### Settings

- API-ключ (хранится только на сервере, клиент видит маску)
- Путь к `.blend` и Blender
- Бюджеты по умолчанию (токены, время)
- Максимальное число параллельных jobs

---

## Создание анимации

1. Открыть дашборд → **New Animation**
2. Выбрать упражнение и вариант
3. Опционально: снять галочку «Use cached spec», если нужно заново написать спецификацию
4. Установить бюджеты (или оставить по умолчанию)
5. Нажать **Start**

Job появится в дашборде и начнёт выполняться. При `max_parallel=2` и запуске третьего — он встанет в очередь (QUEUED).

### Поддерживаемые упражнения (из коробки)

| Упражнение | Варианты |
|-----------|----------|
| Push Up | standard, diamond, wide |
| Squat | standard, barbell, sumo |
| Bench Press | flat, incline, decline |
| Deadlift | standard, sumo, romanian |
| Pull Up | standard, wide, chin_up |

Любые другие упражнения можно задать вручную — система использует Trainer (Opus) для написания спецификации с нуля.

---

## Структура проекта

```
AnimationPipeline/
│
├── server.py               ← FastAPI: REST API + WebSocket + static SPA
├── job_manager.py          ← JobManager, RunningJob, EventBus
│
├── orchestrator.py         ← State machine (INIT → DONE)
├── blender_bridge.py       ← Запуск Blender headless как subprocess
├── ecorche_rig.py          ← Rig Library: IK-солверы, binary search, snapshot
├── pose_verifier.py        ← Числовая проверка поз против constraints
├── animation_verifier.py   ← Проверка всех кадров анимации
├── animator.py             ← Dense keyframing (IK на каждом фрейме)
├── exporter.py             ← FBX export (bake IK→FK + static/animated equipment)
├── render_views.py         ← 4-камерный рендер (запускается в Blender)
├── tier_manager.py         ← Управление skill-файлами (T1/T2/T3)
├── orchestrator_integration.py  ← Phase4Integration: LEARNING state
├── rig_db.yaml             ← База данных рига (Tier 1 skill)
│
├── agents/
│   ├── trainer_spec.py     ← Trainer Spec Writer (Opus vision)
│   ├── trainer_review.py   ← Trainer Review + Haiku pre-screen
│   ├── experience_extractor.py  ← Извлечение принципов из лога
│   └── spec_cache.py       ← Кеш Exercise Specifications
│
├── client/                 ← React SPA (исходники)
│   └── src/
│       ├── App.jsx
│       ├── hooks/
│       │   ├── useWebSocket.js
│       │   └── useJobData.js
│       ├── pages/
│       │   ├── Dashboard.jsx
│       │   ├── JobDetail.jsx
│       │   └── Settings.jsx
│       └── components/
│           ├── JobCard.jsx
│           ├── PipelineStages.jsx
│           ├── NewAnimationDialog.jsx
│           ├── RenderGrid.jsx
│           └── LogViewer.jsx
│
├── client_dist/            ← Собранный React SPA (раздаётся сервером)
│
├── data/                   ← Создаётся автоматически при первом запуске
│   ├── settings.json
│   ├── specs/              ← Кеш Exercise Specifications
│   └── jobs/               ← История jobs
│       └── <job_id>/
│           ├── meta.json   ← Статус, метаданные
│           ├── events.jsonl ← Append-only лог событий
│           ├── renders/    ← Рендеры (side, front, top, detail)
│           ├── agents/     ← Ответы агентов
│           └── output/     ← FBX + JSON
│
├── skills/                 ← Накопленные знания системы
│   ├── tier1_core/         ← Универсальные принципы рига
│   ├── tier2_categories/   ← По типу упражнений (prone, supine, standing)
│   └── tier3_exercises/    ← Конкретные упражнения
│
└── requirements.txt
```

---

## Хранение данных

Все данные — файлы на диске, БД не используется.

| Файл/папка | Содержимое |
|-----------|-----------|
| `data/settings.json` | Настройки сервера (API ключ, пути, бюджеты) |
| `data/specs/` | Кеш Exercise Specifications. При повторном запуске того же упражнения пропускает этап написания спецификации (~10K токенов Opus) |
| `data/jobs/<id>/meta.json` | Статус job, timestamps, счётчики токенов |
| `data/jobs/<id>/events.jsonl` | Все события пайплайна, append-only. При рестарте сервера история сохраняется |
| `skills/` | Накопленные принципы. Автоматически обновляются после каждого успешного цикла через Experience Extractor |

---

## Стоимость одного job

Ориентировочные цифры для одного упражнения без кеша:

| Агент | Модель | Токены | Стоимость |
|-------|--------|--------|----------|
| Trainer Spec Writer | Opus | ~10K | ~$0.15 |
| Poser × 2 позы × ~2 итерации | Sonnet | ~12K | ~$0.04 |
| Pre-screen × 2 | Haiku | ~1K | ~$0.001 |
| Trainer Review × 2 | Opus | ~16K | ~$0.24 |
| Animator | Sonnet | ~2K | ~$0.01 |
| Final Trainer | Opus | ~10K | ~$0.15 |
| Experience Extractor | Opus | ~3K | ~$0.05 |
| **Итого** | | **~54K** | **~$0.65** |

При использовании кешированной спецификации (`use_cached_spec=true`) — экономия ~10K токенов Opus (~$0.15).

---

## Разработка фронтенда

Если нужно изменить React SPA:

```bash
cd client
npm install
npm run dev      # dev-сервер на :5173 с HMR и proxy на :8000
npm run build    # пересобрать в client_dist/
```

Переменные не нужны — Vite проксирует `/api/*` на `http://localhost:8000` при разработке.

---

## Сценарии деплоя

### A. Всё локально
```bash
python server.py
# → http://localhost:8000
```

### B. Сервер в сети
```bash
python server.py --host 0.0.0.0
# → http://<ip>:8000 с любого устройства в сети
```

### C. Удалённый сервер (systemd)
```ini
[Unit]
Description=Animation Pipeline Server

[Service]
WorkingDirectory=/path/to/AnimationPipeline
ExecStart=/path/to/.venv/bin/python server.py --host 0.0.0.0
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

Для HTTPS — nginx reverse proxy перед сервером.

---

## Устранение проблем

**Job сразу переходит в ESCALATED**

- Проверить путь к `.blend` в Settings → файл должен существовать и содержать `Armature_Ecorche`
- Проверить что Blender запускается: `blender --version`
- Посмотреть вкладку **Log** в детальном виде job — там будет точная причина

**API ключ не проходит тест**

- Убедиться что ключ начинается с `sk-ant-`
- Проверить доступ к `api.anthropic.com` с сервера
- Убедиться что на аккаунте есть баланс и доступ к claude-opus-4-6

**Рендеры не появляются**

- Blender должен поддерживать headless рендер (нужен GPU или CPU renderer)
- Проверить что в `.blend` настроен рендер-движок (Cycles или EEVEE)

**WebSocket не подключается**

- При открытии через `file://` WebSocket не работает — открывать только через `http://localhost:8000`
- При работе за reverse proxy — убедиться что proxy передаёт `Upgrade: websocket` заголовок
