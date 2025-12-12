import mysql.connector
from fastapi import FastAPI, Request, Form, HTTPException, Depends
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from datetime import datetime
import json
import uvicorn
# Предполагается, что константы Config и SECRET_KEY импортируются отсюда
from config import *  # Import all configuration constants (Config, SECRET_KEY, MOCK_phone, etc.)

# --- 1. НАСТРОЙКА FASTAPI И ИНИЦИАЛИЗАЦИЯ РЕСУРСОВ ---

app = FastAPI(
    title="Kudryashka Loyalty CRM",
    description="Backend API for customer loyalty and administration panels."
)

# Добавление Session Middleware для управления состоянием сессии пользователя
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY)

# Подключение статических файлов (CSS, JavaScript, изображения)
app.mount("/static", StaticFiles(directory="static"), name="static")

# Инициализация шаблонизатора Jinja2 для рендеринга HTML
templates = Jinja2Templates(directory="templates")


# --- 2. УТИЛИТЫ БАЗЫ ДАННЫХ (DB UTILITIES) ---

def get_db_connection():
    """
    Устанавливает соединение с базой данных MySQL, используя параметры из Config.

    :return: Объект соединения MySQL или None в случае ошибки.
    """
    try:
        conn = mysql.connector.connect(
            host=Config.MYSQL_HOST,
            user=Config.MYSQL_USER,
            password=Config.MYSQL_PASSWORD,
            database=Config.MYSQL_DB
        )
        return conn
    except mysql.connector.Error as err:
        # В профессиональной среде здесь используется логгер (logging.error), а не print
        print(f"ERROR: Database Connection Failure: {err}")
        return None


def get_user_promocodes(phone: str):
    """
    Извлекает ВСЕ промокоды (активные, использованные, просроченные) для данного пользователя.
    Включает как персональные (user_id = phone), так и общие (user_id IS NULL) коды.

    :param phone: Номер телефона пользователя (str).
    :return: Список словарей с данными промокодов или пустой список в случае ошибки/отсутствия.
    """
    conn = get_db_connection()
    if conn is None:
        return []

    cursor = conn.cursor(dictionary=True)
    try:
        query = """
            SELECT 
                code, discount_percent, type, description, 
                value, expire_at
            FROM promocodes
            -- Условие: код либо общий, либо присвоен данному пользователю
            WHERE user_id IS NULL OR user_id = %s
        """
        cursor.execute(query, (phone,))
        promocodes = cursor.fetchall()

        # Постобработка и валидация данных для фронтенда
        current_date = datetime.now().date()
        for promo in promocodes:
            # Форматирование значения скидки для отображения
            promo['display_value'] = f"{int(promo['discount_percent'])}%"
            promo['numeric_value'] = promo['discount_percent']

            # Логика актуализации статуса: проверка на просроченность
            if promo['type'] == 'active' and promo['expire_at'] and promo['expire_at'] < current_date:
                promo['type'] = 'expired'

            # Удаление внутреннего поля, не нужного на клиенте
            del promo['discount_percent']
            # print(promo) # Отладочный вывод

        return promocodes
    except mysql.connector.Error as err:
        # Логирование ошибки БД
        print(f"ERROR: Failed to fetch user promocodes for {phone}: {err}")
        return []
    finally:
        # Гарантированное закрытие ресурсов
        if conn and conn.is_connected():
            cursor.close()
            conn.close()


# --- 3. СЕРВИСНЫЕ УТИЛИТЫ И КОНФИГУРАЦИЯ БИЗНЕС-ЛОГИКИ ---

# Список координат и названий салонов для отображения на карте
SALON_LOCATIONS = [
    (48.462023231714504, 135.12746443924186, "Салон Кудряшка")
]


def generate_google_maps_link(locations: list):
    """
    Генерирует универсальный URL для Google Maps, отображающий заданные гео-точки.

    :param locations: Список кортежей (latitude, longitude, title).
    :return: Сформированный URL-адрес Google Maps.
    """
    base_url = "https://www.google.com/maps/search/"  # Базовый URL для Google Maps

    if not locations:
        # Возвращаем заглушку, если точек нет
        return f"{base_url}/?q="

    # Формат запроса для нескольких маркеров: q=Lat1,Lon1|Lat2,Lon2|...
    # Используем '+' вместо '|' для лучшей совместимости в некоторых браузерах/приложениях
    query_parts = [f"{lat},{lon}" for lat, lon, title in locations]
    query_string = f"?q={'+'.join(query_parts)}"

    # Для production: следует использовать https, а не http
    return base_url + query_string


def require_admin(request: Request):
    """
    Зависимость FastAPI для проверки авторизации и прав администратора.
    Используется в маршрутах администратора (Depends(require_admin)).

    :param request: Объект запроса FastAPI.
    :return: Номер телефона администратора (str) или RedirectResponse на /login или /dashboard.
    """
    user_phone = request.session.get("phone")
    if not user_phone:
        # Пользователь не авторизован - перенаправление на страницу входа
        return RedirectResponse(url="/login", status_code=302)

    conn = get_db_connection()
    if conn is None:
        # Если нет подключения к БД, перенаправляем на дашборд (клиентский), чтобы избежать блокировки
        print("WARNING: DB is unavailable during admin check. Redirecting to dashboard.")
        return RedirectResponse(url="/dashboard", status_code=302)

    cursor = conn.cursor()
    try:
        # Проверка флага is_admin в таблице users
        query = "SELECT is_admin FROM users WHERE phone = %s"
        cursor.execute(query, (user_phone,))
        result = cursor.fetchone()

        # MySQL возвращает 0/1. Проверяем, что is_admin равен 1 (True)
        is_admin = result and result[0] == 1

        if not is_admin:
            # Авторизован, но нет прав администратора - перенаправление на клиентский дашборд
            return RedirectResponse(url="/dashboard", status_code=302)

        # Права подтверждены - возвращаем телефон для использования в маршруте
        return user_phone
    finally:
        # Гарантированное закрытие ресурсов
        cursor.close()
        conn.close()


def get_user_data(phone):
    """
    Извлекает основные данные пользователя: баланс, имя и статус администратора.

    :param phone: Номер телефона пользователя (str).
    :return: Словарь с данными пользователя или None.
    """
    # Мок-данные для тестовых номеров (если БД недоступна или пользователь не найден)
    if phone == MOCK_phone:
        return {"phone": MOCK_phone, "user_name": "Анна (Мок)", "balance": 420.50, "is_admin": False}
    if phone == MOCK_ADMIN_PHONE:
        return {"phone": MOCK_ADMIN_PHONE, "user_name": "Админ Кудряшка", "balance": 9999.00, "is_admin": True}

    conn = get_db_connection()
    if conn is None:
        return None

    cursor = conn.cursor(dictionary=True)
    query = "SELECT phone, user_name, balance, is_admin FROM users WHERE phone = %s"

    try:
        cursor.execute(query, (phone,))
        user = cursor.fetchone()
        return user
    except mysql.connector.Error as err:
        print(f"ERROR: Failed to fetch user data for {phone}: {err}")
        return None
    finally:
        cursor.close()
        conn.close()


def get_transaction_history(phone: str):
    """
    Извлекает полную историю транзакций для указанного номера телефона.

    :param phone: Номер телефона пользователя (str).
    :return: Список словарей с данными транзакций, отсортированный по дате.
    """
    conn = get_db_connection()
    if conn is None:
        return []

    cursor = conn.cursor(dictionary=True)
    try:
        query = """
            SELECT 
                amount, 
                type, 
                description, 
                -- Используем псевдоним 'created_at' для единообразия в шаблоне
                transaction_date AS created_at 
            FROM transactions 
            WHERE phone = %s 
            ORDER BY transaction_date DESC
        """
        # Важно: SQL-запрос параметризован для защиты от SQL-инъекций
        cursor.execute(query, (phone,))
        history = cursor.fetchall()
        return history
    except mysql.connector.Error as err:
        print(f"ERROR: Failed to fetch transaction history for {phone}: {err}")
        return []
    finally:
        cursor.close()
        conn.close()


def get_all_users():
    """
    Извлекает список всех пользователей из БД для отображения в админ-панели.

    :return: Список словарей с данными пользователей.
    """
    conn = get_db_connection()
    if conn is None:
        # Мок-данные для демонстрации, если нет подключения
        return [
            {"phone": MOCK_phone, "user_name": "Анна (Мок)", "balance": 420.50},
            {"phone": MOCK_ADMIN_PHONE, "user_name": "Админ Кудряшка", "balance": 9999.00},
            {"phone": '79991112233', "user_name": "Игорь", "balance": 150.00}
        ]

    cursor = conn.cursor(dictionary=True)
    query = "SELECT phone, user_name, balance, is_admin FROM users ORDER BY created_at DESC"

    try:
        cursor.execute(query)
        users = cursor.fetchall()
        return users
    except mysql.connector.Error as err:
        print(f"ERROR: Failed to fetch all users: {err}")
        return []
    finally:
        cursor.close()
        conn.close()


def get_all_promocodes():
    """
    Извлекает список всех промокодов из БД для админ-панели.

    :return: Список словарей с данными промокодов.
    """
    conn = get_db_connection()
    if conn is None:
        return []

    cursor = conn.cursor(dictionary=True)
    try:
        query = """
            SELECT code, type, status, description, value, expire_at, user_id, redeemed_at
            FROM promocodes
            ORDER BY created_at DESC
        """
        cursor.execute(query)
        promocodes = cursor.fetchall()
        return promocodes
    except mysql.connector.Error as err:
        print(f"ERROR: Failed to fetch all promocodes: {err}")
        return []
    finally:
        cursor.close()
        conn.close()


# --- 4. МАРШРУТЫ АВТОРИЗАЦИИ И КЛИЕНТСКОГО ИНТЕРФЕЙСА (PUBLIC ROUTES) ---

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    """
    Корневой маршрут. Перенаправляет авторизованных пользователей на /dashboard или /admin,
    неавторизованных - на /login.
    """
    if "phone" in request.session:
        # Проверка прав авторизованного пользователя
        user_data = get_user_data(request.session["phone"])
        if user_data and user_data.get("is_admin"):
            return RedirectResponse(url="/admin", status_code=302)
        return RedirectResponse(url="/dashboard", status_code=302)
    # Пользователь не в сессии - перенаправление на логин
    return RedirectResponse(url="/login", status_code=302)


@app.post("/login")
@app.get("/login")
async def login(request: Request, phone: str = Form(None), ref: str = None):
    """
    Обрабатывает GET (отображение формы) и POST (отправка номера телефона) запросы.
    Также обрабатывает входящие реферальные ссылки (параметр 'ref').
    """
    conn = get_db_connection()

    # 1. Обработка GET запроса (Отображение формы логина)
    if request.method == "GET":
        if conn: conn.close()

        response = templates.TemplateResponse("login.html", {"request": request})

        # ЛОГИКА РЕФЕРАЛЬНОЙ ССЫЛКИ: Сохранение телефона реферера в HTTP-only куки
        if ref and ref.isdigit():
            if get_user_data(ref):
                # Реферер найден - сохраняем
                # Настройки куки: httponly=True (защита от XSS), max_age=30 дней, path="/"
                response.set_cookie(key="referrer_phone", value=ref, httponly=True, max_age=3600 * 24 * 30, path="/")
            else:
                # Реферер не найден - удаляем старую куку
                response.delete_cookie(key="referrer_phone", path="/")
        # Удаляем куку реферера, если пользователь пришел не по ссылке (для чистоты)
        elif "referrer_phone" in request.cookies:
            response.delete_cookie(key="referrer_phone", path="/")

        return response

    # 2. Обработка POST запроса (Отправка номера телефона)
    # Валидация входных данных
    if not phone or not phone.isdigit() or len(phone) < 10:
        if conn: conn.close()
        return templates.TemplateResponse("login.html",
                                          {"request": request, "error": "Введите корректный номер телефона."})

    if conn is None:
        # Обработка ошибки подключения к БД
        return templates.TemplateResponse("login.html", {"request": request, "error": "Ошибка подключения к БД."})

    cursor = conn.cursor()

    try:
        # A. Проверка существования пользователя. Если не существует - создание нового аккаунта.
        check_user_query = "SELECT phone FROM users WHERE phone = %s"
        cursor.execute(check_user_query, (phone,))
        user_exists = cursor.fetchone()

        if not user_exists:
            # Создание нового пользователя с именем "Гость"
            insert_user_query = "INSERT INTO users (phone, user_name) VALUES (%s, 'Гость')"
            cursor.execute(insert_user_query, (phone,))
            conn.commit()  # Промежуточный коммит для создания пользователя

        # C. Сохранение временного кода (имитация отправки SMS)
        # Удаление старых кодов
        delete_query = "DELETE FROM temp_codes WHERE phone = %s"
        cursor.execute(delete_query, (phone,))

        # Вставка нового кода (используется статический, т.к. нет SMS-шлюза)
        insert_query = "INSERT INTO temp_codes (phone, code) VALUES (%s, %s)"
        cursor.execute(insert_query, (phone, STATIC_VERIFICATION_CODE))

        conn.commit()  # Коммит операции с кодом

        # D. Перенаправление на страницу проверки кода, сохраняя телефон во временной куке
        response = RedirectResponse(url="/verify", status_code=302)
        # Кука "temp_phone" действует 5 минут
        response.set_cookie(key="temp_phone", value=phone, httponly=True, max_age=300, path="/")
        return response

    except mysql.connector.Error as err:
        conn.rollback()  # Откат транзакции при ошибке БД
        return templates.TemplateResponse("login.html",
                                          {"request": request, "error": f"Ошибка БД при авторизации: {err}"})
    finally:
        # Гарантированное закрытие ресурсов
        cursor.close()
        conn.close()


@app.get("/api/map_link")
async def get_map_link():
    """API-маршрут для получения URL-адреса Google Maps с метками салонов."""
    try:
        map_url = generate_google_maps_link(SALON_LOCATIONS)
        return {"success": True, "url": map_url}
    except Exception as e:
        # Логирование критической ошибки
        raise HTTPException(status_code=500, detail=f"Internal Server Error: Failed to generate map link. Details: {e}")


@app.get("/verify")
async def verify_get(request: Request):
    """Отображение страницы ввода кода подтверждения."""
    phone = request.cookies.get("temp_phone")
    if not phone:
        # Если нет временной куки, значит, не прошел шаг /login
        return RedirectResponse(url="/login", status_code=302)

    return templates.TemplateResponse("verify_code.html", {"request": request, "phone": phone})


@app.post("/verify")
async def verify_post(request: Request, code: str = Form(...)):
    """Обработка POST-запроса с кодом подтверждения."""
    phone = request.cookies.get("temp_phone")
    if not phone:
        return RedirectResponse(url="/login", status_code=302)

    conn = get_db_connection()
    if conn is None:
        return templates.TemplateResponse("verify_code.html",
                                          {"request": request, "phone": phone, "error": "Ошибка подключения к БД."})

    cursor = conn.cursor()

    try:
        # 1. Проверка кода: соответствие номеру, коду и срок действия (5 минут)
        query = "SELECT code FROM temp_codes WHERE phone = %s AND code = %s AND created_at >= DATE_SUB(NOW(), INTERVAL 5 MINUTE)"
        cursor.execute(query, (phone, code))
        valid_code = cursor.fetchone()

        if valid_code:
            # 2. Успешная авторизация
            delete_query = "DELETE FROM temp_codes WHERE phone = %s"
            cursor.execute(delete_query, (phone,))

            # 3. Проверка прав администратора для определения маршрута редиректа
            is_admin_query = "SELECT is_admin FROM users WHERE phone = %s"
            cursor.execute(is_admin_query, (phone,))
            result = cursor.fetchone()
            is_admin = result and result[0] == 1

            # 4. Установка сессии
            request.session["phone"] = phone

            # Определение маршрута
            redirect_url = "/admin" if is_admin else "/dashboard"

            # 5. Коммит, закрытие ресурсов и редирект
            conn.commit()

            response = RedirectResponse(url=redirect_url, status_code=302)
            # Удаление временной куки после успешной проверки
            response.delete_cookie(key="temp_phone", path="/")

            return response

        else:
            # Код неверный или просрочен
            return templates.TemplateResponse("verify_code.html", {"request": request, "phone": phone,
                                                                   "error": "Неверный или просроченный код. Попробуйте снова."})

    except mysql.connector.Error as err:
        conn.rollback()  # Откат при ошибке БД
        return templates.TemplateResponse("verify_code.html",
                                          {"request": request, "phone": phone, "error": f"Ошибка БД: {err}"})
    finally:
        # Гарантированное закрытие
        if conn and conn.is_connected():
            cursor.close()
            conn.close()


@app.get("/dashboard", response_class=Response)
async def dashboard(request: Request):
    """
    Личный кабинет пользователя. Отображает баланс и правила.
    Обрабатывает логику активации реферальной связи.
    """
    if "phone" not in request.session:
        return RedirectResponse(url="/login", status_code=302)

    phone = request.session["phone"]
    user_data = get_user_data(phone)

    if not user_data:
        # Если данные пользователя не найдены (например, удален), сбрасываем сессию
        request.session.pop("phone", None)
        return RedirectResponse(url="/login", status_code=302)

    # Проверка на админа (двойная защита)
    if user_data.get("is_admin"):
        return RedirectResponse(url="/admin", status_code=302)

    # Бизнес-правила лояльности
    how_to_earn = "5% от каждого вашего чека возвращается на бонусный счёт!"
    how_to_spend = [
        "25% — на оплату комплексных услуг",
        "50% — на дополнительные услуги"
    ]

    # Рендеринг шаблона
    response = templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "user": user_data,
            "how_to_earn": how_to_earn,
            "how_to_spend": how_to_spend
        }
    )

    # --- ЛОГИКА АКТИВАЦИИ РЕФЕРАЛЬНОЙ СВЯЗИ ---
    referrer_phone = request.cookies.get("referrer_phone")

    if referrer_phone:
        conn = get_db_connection()
        if conn:
            cursor = conn.cursor()
            try:
                if referrer_phone != phone:  # Проверка, что не реферит сам себя
                    # 1. Проверка: связь должна быть создана только один раз
                    check_ref_query = "SELECT id FROM referrals WHERE referred_user_id = %s"
                    cursor.execute(check_ref_query, (phone,))
                    ref_exists = cursor.fetchone()

                    if not ref_exists:
                        # 2. Создание реферальной записи в БД
                        insert_ref_query = """
                            INSERT INTO referrals (referrer_user_id, referred_user_id) 
                            VALUES (%s, %s)
                        """
                        cursor.execute(insert_ref_query, (referrer_phone, phone))
                        conn.commit()
                        print(f"INFO: New referral link established: {referrer_phone} invited {phone}")

                        # TODO: Здесь можно добавить логику начисления бонусов за регистрацию
                        # (бонусы рефереру и рефералу).

            except mysql.connector.Error as err:
                conn.rollback()
                print(f"ERROR: DB error during referral link processing: {err}")
            finally:
                if conn and conn.is_connected():
                    cursor.close()
                    conn.close()

        # 3. Удаление куки реферера после обработки
        response.delete_cookie(key="referrer_phone", path="/")

    return response


@app.get("/history", response_class=HTMLResponse)
async def history_dashboard(request: Request):
    """Страница истории транзакций для авторизованного пользователя."""
    if "phone" not in request.session:
        return RedirectResponse(url="/login", status_code=302)

    phone = request.session["phone"]
    user_data = get_user_data(phone)

    # Предотвращение доступа админа
    if user_data and user_data.get("is_admin"):
        return RedirectResponse(url="/admin", status_code=302)

    # Получение истории
    history = get_transaction_history(phone)

    return templates.TemplateResponse(
        "history.html",
        {
            "request": request,
            "user": user_data,
            "history": history
        }
    )


@app.get("/logout", response_class=RedirectResponse)
async def logout(request: Request):
    """Завершение сессии пользователя и перенаправление на страницу входа."""
    request.session.pop("phone", None)
    return RedirectResponse(url="/login", status_code=302)


# --- 5. МАРШРУТЫ АДМИНИСТРАТОРА (ADMIN PANEL ROUTES) ---

@app.get("/admin", response_class=HTMLResponse)
async def admin_main(
        request: Request,
        # Использование зависимости для аутентификации и авторизации администратора
        phone: str = Depends(require_admin)
):
    """
    Главная страница администратора. Отображает список пользователей и промокодов.

    :param phone: Номер телефона администратора, возвращенный зависимостью require_admin.
    """
    user_data = get_user_data(phone)  # Получение данных администратора для отображения

    # Загрузка всех необходимых данных для админ-панели
    users = get_all_users()
    promocodes = get_all_promocodes()

    return templates.TemplateResponse(
        "admin_index.html",
        {
            "request": request,
            "user": user_data,
            "users": users,
            "promocodes": promocodes
        }
    )


# --- 6. API АДМИНИСТРАТОРА (ADMIN API ENDPOINTS) ---

# ... (Остальные API-маршруты get_mock_promocodes, api_promocodes - опущены для краткости) ...


@app.post("/api/admin/create_promocode")
async def create_promocode(
        request: Request,
        admin_phone: str = Depends(require_admin),  # Проверка прав администратора
        code: str = Form(...),
        value: float = Form(...),
        type: str = Form(...),
        description: str = Form(...),
        expire_at: str = Form(None),
        user_phone: str = Form(None)
):
    """
    API для создания нового общего или персонального промокода.
    """
    conn = get_db_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail="Database connection error")

    cursor = conn.cursor()

    try:
        # 1. Валидация: Проверка существования пользователя, если код персональный
        if user_phone:
            user_check_query = "SELECT phone FROM users WHERE phone = %s"
            cursor.execute(user_check_query, (user_phone,))
            if not cursor.fetchone():
                raise HTTPException(status_code=400, detail=f"Пользователь с номером {user_phone} не найден.")

        # 2. Валидация: Проверка на дублирование кода
        code_check_query = "SELECT code FROM promocodes WHERE code = %s"
        cursor.execute(code_check_query, (code,))
        if cursor.fetchone():
            raise HTTPException(status_code=400, detail=f"Промокод '{code}' уже существует.")

        # 3. Вставка нового промокода в БД
        # ВНИМАНИЕ: Проверьте соответствие полей 'id' и 'discount_percent' в вашей схеме БД!
        # Предполагаем, что 'id' - это user_id, а 'discount_percent' - это value
        insert_query = """
            INSERT INTO promocodes (user_id, code, discount_percent, type, description, expire_at) 
            VALUES (%s, %s, %s, %s, %s, %s)
        """
        # Порядок данных: user_id (или None), code, value, type='active', description, expire_at
        data = (user_phone if user_phone else None, code, value, 'active', description, expire_at)

        cursor.execute(insert_query, data)
        conn.commit()

        target = f"пользователя {user_phone}" if user_phone else "общий"
        return {"success": True,
                "message": f"Промокод '{code}' ({value}{'%' if type == 'active' else 'ед.'}) успешно создан для {target}!"}

    except mysql.connector.Error as err:
        conn.rollback()  # Откат при ошибке БД
        # Логирование ошибки
        raise HTTPException(status_code=500, detail=f"Database Error on create promocode: {err}")
    finally:
        # Гарантированное закрытие
        cursor.close()
        conn.close()


@app.post("/api/admin/update_balance")
async def update_balance(
        request: Request,
        admin_phone: str = Depends(require_admin),  # Проверка прав администратора
        phone: str = Form(...),
        amount: float = Form(...)  # Положительное для начисления, отрицательное для списания
):
    """
    API для начисления или списания бонусного баланса пользователя.
    Также создает запись в истории транзакций.
    """
    if amount == 0:
        raise HTTPException(status_code=400, detail="Amount must be non-zero.")

    conn = get_db_connection()
    if conn is None:
        raise HTTPException(status_code=500, detail="Database connection error")

    cursor = conn.cursor()
    try:
        # 1. Обновление баланса пользователя (используем параметризованный запрос)
        update_query = "UPDATE users SET balance = balance + %s WHERE phone = %s"
        cursor.execute(update_query, (amount, phone))

        # 2. Добавление записи в таблицу TRANSACTIONS
        action_type = 'ADMIN_CREDIT' if amount > 0 else 'ADMIN_DEBIT'
        # Указание, кто из администраторов выполнил операцию
        description = f"{'Начисление' if amount > 0 else 'Списание'} бонусов администратором ({admin_phone})"

        transaction_query = """
            INSERT INTO transactions (phone, type, amount, description) 
            VALUES (%s, %s, %s, %s)
        """
        cursor.execute(transaction_query, (phone, action_type, amount, description))

        conn.commit()  # Коммит обеих операций
        return {"success": True,
                "message": f"Баланс пользователя {phone} успешно {'пополнен' if amount > 0 else 'списан'} на {abs(amount)}!"}
    except mysql.connector.Error as err:
        conn.rollback()  # Откат при ошибке БД
        # Логирование ошибки
        raise HTTPException(status_code=500, detail=f"Database Error on balance update: {err}")
    finally:
        # Гарантированное закрытие
        cursor.close()
        conn.close()


@app.get("/api/promocodes")
async def get_promocodes(request: Request):
    """
    API для получения списка активных (и неактивных) промокодов для авторизованного клиента.
    """
    # Извлечение телефона из сессии
    phone = request.session.get("phone")
    if not phone:
        # 401 Unauthorized
        raise HTTPException(status_code=401, detail="Unauthorized")

    # Вызов бизнес-логики
    promocodes = get_user_promocodes(phone)

    # Возвращение данных клиенту (клиентский JS должен их отфильтровать по статусу)
    return {"promocodes": promocodes}


# --- 7. ЗАПУСК СЕРВЕРА (SERVER BOOTSTRAP) ---

if __name__ == "__main__":
    # Запуск Uvicorn с указанием хоста и порта
    uvicorn.run(app, host="0.0.0.0", port=8000)