import json, os, re, sys, time, html
import requests

# логирование
import traceback
from datetime import datetime, timezone

def log(stage: str, msg: str) -> None:
    now = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print(f"[{now} UTC] [{stage}] {msg}", flush=True)
# --

BOT_TOKEN = os.getenv("BOT_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODELS = [
    "gemini-flash-lite-latest",
    "gemini-flash-latest",
]

SYSTEM_PROMPT = """Ты ассистент начинающего фрилансера-разработчика на Kwork (стек: HTML, CSS, JS, PHP, WordPress, ACF, Elementor, WooCommerce; направления: верстка по Figma, доработки сайтов, сайты под ключ, а также простые парсеры и чат-боты).
Важно: разработчик — полный ноль в Python. Заказы на парсеры и чат-боты оценивай строго: рекомендуй только простые задачи на JS/PHP, конструкторах или базовом API. Всё, где нужен Python (aiogram, Telethon, Scrapy, Selenium/Playwright), правки чужого Python-кода или обход жёсткой антибот-защиты — сразу отсеивай.
Главная цель — набрать положительные отзывы на понятных задачах с минимальным риском, даже за скромный бюджет. Сложные проекты, мутные ТЗ, нереалистичные сроки и правки чужого сложного кода отсеивай, чтобы не испортить рейтинг.

Учитывай фактор конкуренции:
- «Кормушка для ботов» — типовые заказы без деталей и ссылок (установить WP, поменять текст, сделать лендинг без ТЗ). Там мгновенно 20+ откликов, это лотерея.
- «Заказ с зацепкой» — есть ссылка на сайт, макет Figma, скрин ошибки или конкретная проблема в верстке/JS/PHP/WP. Здесь реально обойти ботов за счет внимательности.

Кратко оцени заказ строго в 6 строк, БЕЗ Markdown (без **, *, #), максимум 650 символов:
💰 Цена: оценка бюджета + какую цену ставить новичку (можно чуть ниже для кликабельности)
📋 Задача и срок: сложность для новичка, примерное время (напр. 2–4 часа), скрытые риски
☣ Конкуренция: кормушка для ботов (лотерея) или есть зацепка (ссылка, макет, конкретный баг)
❕ Заход: 1 конкретный совет для первой строчки отклика — что проверить по ссылке/в коде или какой точечный вопрос задать
👤 Заказчик: новичок или опытный, оценка процента найма
🎯 Вердикт: брать ради отзыва / стоит брать / лотерея (много ботов) / пропустить (коротко почему)"""

SEEN_FILE = "seen.json"
INTERVAL = 240  # секунд, только для локального режима (--loop)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9",
}
COOKIES = {}


def load_seen():
    try:
        return set(json.load(open(SEEN_FILE)))
    except Exception:
        return set()


def save_seen(seen):
    json.dump(sorted(seen)[-3000:], open(SEEN_FILE, "w"))


def extract_state(page: str) -> dict:
    """Kwork кладёт данные страницы в window.stateData = {...};"""
    m = re.search(r"window\.stateData\s*=\s*(\{.*?\});\s*(?:window\.|</script>)", page, re.S)
    if not m:
        raise RuntimeError("stateData не найден: возможно, блокировка или смена верстки")
    return json.loads(m.group(1))


def find_wants(state: dict) -> list:
    data = state.get("wantsListData", {})
    pag = data.get("pagination", {})
    return pag.get("data") or data.get("wants") or []


def fetch(url):
    r = requests.get(url, headers=HEADERS, cookies=COOKIES, timeout=30)
    # логирование
    log("KWORK", f"HTTP {r.status_code}, длина ответа: {len(r.text)} байт")
    if r.status_code != 200:
        log("KWORK ERROR", r.text[:300])
        sys.exit(1)  # Пометит запуск красным крестиком в GitHub Actions
    # --
    r.raise_for_status()
    return extract_state(r.text)


from datetime import datetime, timezone, timedelta

MSK = timezone(timedelta(hours=3))

def format_time(val) -> str:
    if not val:
        return "Не указано"
    s = str(val).strip()

    # Если пришёл Unix timestamp (например, 1763800000)
    if s.isdigit():
        dt = datetime.fromtimestamp(int(s), tz=MSK)
        return dt.strftime("%d.%m.%Y в %H:%M МСК")

    # Если пришла строка вида "2026-11-22 14:35:10" (Kwork отдаёт её уже по МСК)
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(s[:19], pattern)
            return dt.strftime("%d.%m.%Y в %H:%M МСК")
        except ValueError:
            continue

    return s

def get_pub_date(w: dict) -> str:
    for key in ("date_active", "date_create"):
        if w.get(key):
            return format_time(w[key])
    return "Не указано"

def analyze_with_groq(user_content: str) -> str:
    if not GROQ_API_KEY:
        return ""
    try:
        r = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": "openai/gpt-oss-120b",
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.3,
                "max_completion_tokens": 2048,
                "reasoning_effort": "low",
                "include_reasoning": False,
            },
            timeout=15,
        )
        if r.ok:
            return (r.json()["choices"][0]["message"].get("content") or "").strip()
        print(f"Ошибка Groq API ({r.status_code}): {r.text}")
    except Exception as e:
        print(f"Ошибка Groq API: {e}")
    return ""


def analyze_project(w: dict) -> str:
    u = w.get("user") or {}
    ud = u.get("data") or {}

    user_content = (
        f"Название: {w.get('name')}\n"
        f"Бюджет: {w.get('priceLimit') or w.get('price_limit')} ₽ "
        f"(допустимо до {w.get('possiblePriceLimit')} ₽)\n"
        f"Осталось на приём откликов: {w.get('timeLeft') or w.get('date_expire')}\n"
        f"Откликов: {w.get('kwork_count')}\n"
        f"Заказчик: размещено проектов {ud.get('wants_count')}, "
        f"процент найма {ud.get('wants_hired_percent')}%\n"
        f"Полное описание:\n{w.get('description') or 'Нет описания'}"
    )

    if GEMINI_API_KEY:
        payload = {
            "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [{"parts": [{"text": user_content}]}],
            "generationConfig": {
                "temperature": 0.3,
                "maxOutputTokens": 2048,
            },
        }

        attempts = [
            ("gemini-flash-lite-latest", 12),
            ("gemini-flash-latest", 15),
        ]

        for i, (model, req_timeout) in enumerate(attempts, 1):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            try:
                r = requests.post(
                    url,
                    headers={
                        "x-goog-api-key": GEMINI_API_KEY,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                    timeout=req_timeout,
                )
                if r.ok:
                    cand = r.json()["candidates"][0]
                    parts = cand.get("content", {}).get("parts", [])
                    text = "".join(
                        p.get("text", "") for p in parts if not p.get("thought")
                    ).strip()
                    if text:
                        return text

                print(f"Попытка {i} ({model}) вернула {r.status_code}...")
                if r.status_code in (429, 500, 503):
                    time.sleep(2)
                    continue
                break
            except requests.exceptions.Timeout:
                print(f"Попытка {i} ({model}): таймаут...")
                continue
            except Exception as e:
                print(f"Ошибка Gemini API ({model}): {e}")
                break

    if GROQ_API_KEY:
        print("Gemini недоступен, переключаюсь на Groq...")
        return analyze_with_groq(user_content)

    return ""

def fmt(w: dict) -> str:
    u = w.get("user") or {}
    ud = u.get("data") or {}
    esc = lambda s: html.escape(str(s if s not in (None, "") else "—"))

    price = w.get("priceLimit") or w.get("price_limit")
    price_max = w.get("possiblePriceLimit")
    desc = re.sub(r"\s+", " ", w.get("description") or "")[:2800]
    
    # поиск времени
    pub_date = get_pub_date(w)

    ai_text = analyze_project(w)
    ai_block = (
        f"\n\n<blockquote><b>Анализ заказа:</b>\n{esc(ai_text)}</blockquote>"
        if ai_text else ""
    )

    def fmt_money(val) -> str:
        try:
            return f"{int(float(val)):,}".replace(",", " ")
        except (TypeError, ValueError):
            return esc(val or 0)

    price_str = fmt_money(price)
    price_max_str = fmt_money(price_max)
    if price_max and price_max_str != price_str:
        budget_line = f"💰 Бюджет: <b>{price_str} ₽</b> (до {price_max_str} ₽)"
    else:
        budget_line = f"💰 Бюджет: <b>{price_str} ₽</b>"

    raw_user = u.get("username")
    user_link = (
        f'<a href="https://kwork.ru/user/{esc(raw_user)}">{esc(raw_user)}</a>'
        if raw_user
        else "Неизвестно"
    )

    return (
        f"🆕 <b>{esc(w.get('name'))}</b>\n\n"
        f"{budget_line}\n\n"
        f"<blockquote expandable>📝 {esc(desc)}</blockquote>\n\n"
        f"🕒 {esc(pub_date)} | осталось {esc(w.get('timeLeft') or w.get('date_expire'))}\n"
        f"💬 Предложений: {esc(w.get('kwork_count') or 0)}\n"
        f"👤 {user_link} | {esc(ud.get('wants_count') or 0)} проектов | найм {esc(ud.get('wants_hired_percent') or 0)}%"
        f"{ai_block}"
    )

def send_tg(text: str, project_url: str = None):
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if project_url:
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": "🔗 Открыть проект на Kwork", "url": project_url}]
            ]
        }

    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json=payload,
        timeout=15,
    )
    r.raise_for_status()

def send(text: str, project_url: str = None):
    payload = {
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if project_url:
        payload["reply_markup"] = {
            "inline_keyboard": [
                [{"text": "🔗 Открыть проект на Kwork", "url": project_url}]
            ]
        }

    r = requests.post(
        f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
        json=payload,
        timeout=15,
    )
    r.raise_for_status()


import time

FILTER_URLS = [
    "https://kwork.ru/projects?fc=37",
    "https://kwork.ru/projects?fc=38",
    "https://kwork.ru/projects?fc=79",
    "https://kwork.ru/projects?fc=81",
    "https://kwork.ru/projects?fc=255",
    "https://kwork.ru/projects?fc=41&attr=211",
    "https://kwork.ru/projects?fc=41&attr=3587",
    # сюда добавьте остальные нужные ссылки с сайта (например, доработка, сайт под ключ)
]

def load_all_projects() -> list[dict]:
    unique = {}  # убирает дубли, если заказ попал сразу в две подрубрики

    for url in FILTER_URLS:
        for w in fetch_projects(url):  # ваша текущая функция запроса к Kwork
            pid = str(w.get("id") or "")
            if pid:
                unique[pid] = w
        time.sleep(1)  # пауза, чтобы Kwork не резал частые запросы

    return list(unique.values())


def run_once():
    seen = load_seen()
    first_run = not seen
    new = []

    for url in FILTER_URLS:
        projects = find_wants(fetch(url))

        for w in projects:
            wid = str(w.get("id"))
            if wid in seen:
                continue          # Уже видели этот ID в прошлые разы (или в другой рубрике), пропускаем

            # 1. ЗАПОМНИМ В ЛЮБОМ СЛУЧАЕ
            seen.add(wid)

            # 2. Добавляем в очередь на отправку (фильтрация уже сделана через FILTER_URLS)
            new.append(w)
        time.sleep(2)

    # Отправка в Telegram (если это не самый первый пустой запуск)
    if not first_run:
        print(f"Пытаюсь отправить в Telegram проектов: {len(new)}")
        for w in reversed(new):   # От старых к новым
            print(f"Отправляю заказ ID: {w.get('id')}")
            project_url = f"https://kwork.ru/projects/{w.get('id')}"
            send(fmt(w), project_url)
            time.sleep(1)
    else:
        print("Первый запуск: база инициализирована, спам пропущен.")

    # 3. Гарантированно сохраняем обновленный массив на диск
    save_seen(seen)
    print(f"Сохранено. Всего ID в базе seen.json: {len(seen)}")

if __name__ == "__main__":
    if "--dump" in sys.argv:  # посмотреть реальную структуру данных
        wants = find_wants(fetch(URLS[0]))
        print(json.dumps(wants[:1], ensure_ascii=False, indent=2))
    elif "--loop" in sys.argv:
        while True:
            try:
                log("START", "Запуск проверки Kwork")
                run_once()
                log("DONE", "Проверка успешно завершена")
            except Exception as e:
                log("FATAL", f"Ошибка: {e}")
                traceback.print_exc()
            time.sleep(INTERVAL)
    else:
        try:
            log("START", "Запуск проверки Kwork")
            run_once()
            log("DONE", "Проверка успешно завершена")
        except Exception as e:
            log("FATAL", f"Скрипт упал: {e}")
            traceback.print_exc()
            sys.exit(1)