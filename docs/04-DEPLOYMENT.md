# 04 · Деплой и контейнеризация

## Расположение на сервере atlas

```
/home/kovis/printernaya/Bot/
├── .env
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── sing-box-config.json
├── bot.py
└── src/
    └── ... (модульная кодовая база)
```

- **Пользователь:** `kovis` (группа `docker`, NOPASSWD-sudo)
- **SSH-доступ:** `ssh kovis@192.168.1.204` (ключ ed25519)

## Docker Compose

Один сервис `bot`, контейнер `3dprinter_bot`. Работает не от root. Данные лежат в томе `bot_data` и переживают пересборку. Подключен к сети MES (`mes_default`), портов наружу нет.

## Процедура деплоя (обновление кода)

### 1. Копирование файлов с локальной машины
```bash
# Из PowerShell на Windows (исключая venv):
scp -r bot.py Dockerfile docker-compose.yml .dockerignore requirements.txt src kovis@192.168.1.204:/home/kovis/printernaya/Bot/
```



### 2. Пересборка и запуск
```bash
ssh kovis@192.168.1.204
cd /home/kovis/printernaya/Bot
docker compose up -d --build
```

### 3. Проверка
```bash
docker compose ps          # Статус контейнеров
docker logs 3dprinter_bot --tail 30  # Логи бота
```

## Переменные окружения

Список с пояснениями в [.env.example](../.env.example). Обязательны `BOT_TOKEN` и `USER_ID`.



## Известная проблема: Docker bind-mount inode trap

При обновлении файлов через `mv newfile oldfile` (например, обновление `Caddyfile`) создаётся **новый inode**, а bind-mount одиночного файла в контейнер привязан к старому. Контейнер перестаёт видеть изменения до рестарта.

**Решение:** Использовать `cat newcontent > existingfile` (сохраняет inode) или `docker restart <container>`.
