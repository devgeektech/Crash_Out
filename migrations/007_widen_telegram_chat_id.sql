-- Migration: 007_widen_telegram_chat_id.sql
-- Allow multiple comma-separated Telegram chat IDs (client + team) without VARCHAR(100) truncation.

ALTER TABLE user_settings
    ALTER COLUMN telegram_chat_id TYPE TEXT;
