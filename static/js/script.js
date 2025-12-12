// =================================================================
// Crm Frontend Logic: QR-Code, Promocodes, and Global Listeners
// Версия: 1.0.1
// =================================================================


// --- GLOBAL STATE (3.0) ---
/** @type {string} userPhoneNumber - Номер телефона пользователя, должен быть определен в index.html. */
// const userPhoneNumber = "79001234567"; // Пример
let allPromocodes = [];


// =================================================================
// 1. QR-CODE MODAL LOGIC (3.5)
// =================================================================

const qrModal = document.getElementById('qr-button');
const qrcodeDiv = document.getElementById('qrcode');

/**
 * @function showQrModals
 * Отображает модальное окно QR-кода и генерирует QR-код,
 * содержащий номер телефона пользователя для идентификации.
 */
function showQrModals() {
    qrModal.style.display = "block";

    // Инициализация библиотеки QRCode.js
    // Генерируем QR-код только один раз
    if (qrcodeDiv.children.length === 0) {
        new QRCode(qrcodeDiv, {
            text: userPhoneNumber, // Используется глобальная переменная из шаблона
            width: 180,
            height: 180,
            colorDark : "#5D4037", // Цвет в тон дизайна
            colorLight : "#FFF8E1",
            correctLevel : QRCode.CorrectLevel.H // Высокий уровень коррекции ошибок
        });
    }
}

/**
 * @function closeQrModal
 * Скрывает модальное окно QR-кода.
 */
function closeQrModal() {
    qrModal.style.display = "none";
}


// =================================================================
// 2. PROMOCODES MODAL LOGIC (3.3)
// =================================================================

const promocodesModal = document.getElementById('promocodesModal');
const promocodesList = document.getElementById('promocodesList');
const promocodeTemplate = document.getElementById('promocode-template');
const filterButtonsContainer = document.querySelector('.promocodes-filter'); // Предполагается, что существует контейнер для кнопок фильтрации

/**
 * @function showPromocodesModal
 * Отображает модальное окно промокодов. Триггерит загрузку, если данные еще не получены.
 */
function showPromocodesModal() {
    promocodesModal.style.display = "block";

    // Если данные промокодов еще не загружены
    if (allPromocodes.length === 0) {
        fetchPromocodes();
    } else {
        // Показываем по умолчанию активные (или все) коды
        // Имитируем клик по кнопке 'all' для первичного рендера
        filterPromocodes('all', document.querySelector('.filter-btn[data-filter="all"]'));
    }
}

/**
 * @function closePromocodesModal
 * Скрывает модальное окно промокодов.
 */
function closePromocodesModal() {
    promocodesModal.style.display = "none";
}

/**
 * @async
 * @function fetchPromocodes
 * Асинхронно получает список промокодов пользователя с бэкенда через API.
 */
async function fetchPromocodes() {
    try {
        promocodesList.innerHTML = '<p class="loading-text">Загрузка промокодов...</p>';
        // Использование номера телефона пользователя в запросе
        const response = await fetch(`/api/promocodes`); // API endpoint не требует query-параметра 'phone', если используется сессия

        if (!response.ok) {
            throw new Error(`HTTP error! Status: ${response.status}`);
        }

        const data = await response.json();
        allPromocodes = data.promocodes || []; // Сохранение данных в глобальное состояние

        // Рендерим все коды после успешной загрузки
        filterPromocodes('all', document.querySelector('.filter-btn[data-filter="all"]'));

    } catch (error) {
        console.error("Error fetching promocodes:", error);
        promocodesList.innerHTML = '<p class="error-message">Не удалось загрузить промокоды. Проверьте соединение.</p>';
    }
}

/**
 * @function getStatus
 * Определяет актуальный статус промокода на основе даты истечения и статуса использования.
 * @param {object} promo - Объект промокода.
 * @returns {('active'|'used'|'expired')} - Актуальный статус.
 */
function getStatus(promo) {
    // 1. Проверка на использование (использован или есть дата погашения)
    if (promo.type === 'used' || promo.redeemed_at) {
        return 'used';
    }

    // 2. Проверка на просроченность
    if (promo.expire_at) {
        const expireDate = new Date(promo.expire_at);
        // Сравниваем с текущей датой
        if (expireDate < new Date()) {
            return 'expired';
        }
    }

    // 3. Активен по умолчанию
    return 'active';
}

/**
 * @function renderPromocodes
 * Очищает и заполняет список промокодов на основе отфильтрованных данных.
 * @param {Array<object>} filteredPromocodes - Список промокодов для отображения.
 */
function renderPromocodes(filteredPromocodes) {
    promocodesList.innerHTML = ''; // Очистка списка перед рендером

    if (filteredPromocodes.length === 0) {
        promocodesList.innerHTML = '<p class="loading-text" style="color:#6a6a6a;">Нет промокодов в этой категории.</p>';
        return;
    }

    filteredPromocodes.forEach(promo => {
        const status = getStatus(promo);
        // Клонирование шаблона (использование content для эффективности)
        const clone = promocodeTemplate.content.cloneNode(true);
        const item = clone.querySelector('.promocode-item');

        item.setAttribute('data-status', status);

        // --- Заполнение данных ---
        clone.querySelector('.promo-code-text').textContent = promo.code;

        // Статус
        clone.querySelector('.promo-status-badge').textContent = {
            'active': 'Активный',
            'used': 'Использован',
            'expired': 'Истёк'
        }[status] || 'Неизвестно'; // Добавлено значение по умолчанию

        clone.querySelector('.promo-description-text').textContent = promo.description;

        // Значение (с учетом типа: % или ₽)
        let valueText = promo.numeric_value + (promo.type === 'percent' ? '%' : ' ₽');
        clone.querySelector('.promo-value-text').textContent = valueText;

        // Срок действия
        const expireDate = promo.expire_at ? new Date(promo.expire_at).toLocaleDateString('ru-RU') : 'Бессрочно';
        clone.querySelector('.promo-expire-text').textContent = `Действует до: ${expireDate}`;

        // Дата использования (отображается только для использованных)
        const redeemedText = status === 'used' && promo.redeemed_at
            ? `Использован: ${new Date(promo.redeemed_at).toLocaleString('ru-RU')}`
            : '';
        const redeemedP = clone.querySelector('.promo-redeemed-text');

        if (redeemedText) {
             redeemedP.textContent = redeemedText;
        } else {
             redeemedP.remove(); // Удаляем элемент, если он пуст
        }

        promocodesList.appendChild(clone);
    });
}

/**
 * @function filterPromocodes
 * Фильтрует глобальный список промокодов по заданному статусу и обновляет DOM.
 * @param {('all'|'active'|'used'|'expired')} filterType - Тип фильтрации.
 * @param {HTMLElement} button - Элемент кнопки, который нужно активировать.
 */
function filterPromocodes(filterType, button) {
    // Обновление стилей кнопок фильтрации
    document.querySelectorAll('.filter-btn').forEach(btn => btn.classList.remove('active'));
    button.classList.add('active');

    // Фильтрация данных
    let filtered = allPromocodes.filter(promo => {
        const status = getStatus(promo); // Получение актуального статуса
        if (filterType === 'all') {
            return true;
        }
        return status === filterType;
    });

    // Рендеринг отфильтрованных данных
    renderPromocodes(filtered);
}


// =================================================================
// 3. GLOBAL EVENT LISTENERS (3.6)
// =================================================================

/**
 * @event window.onclick
 * Обработчик глобального клика для закрытия модальных окон при клике вне их.
 */
window.onclick = function(event) {
    if (event.target === qrModal) {
        closeQrModal();
    }
    if (event.target === promocodesModal) {
        closePromocodesModal();
    }
}