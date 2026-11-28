/*
 * Конфигурация frontend для публикации через tuna.
 *
 * 1. Скопируйте этот файл в static/config.local.js:
 *      Windows:  copy static\config.local.example.js static\config.local.js
 *      macOS/Linux: cp static/config.local.example.js static/config.local.js
 * 2. Подставьте публичный HTTPS-адрес backend-туннеля (порт 8080).
 * 3. Перезапускать backend не нужно: файл читает браузер.
 *
 * config.local.js загружается после config.js и переопределяет его значения.
 * Бот этот файл не создаёт и не перезаписывает.
 */
window.APP_CONFIG = Object.assign(window.APP_CONFIG || {}, {
  // Например: "https://lira-backend-1234.tuna.am"
  API_BASE: "https://ВАШ-BACKEND-ТУННЕЛЬ.tuna.am",
});
