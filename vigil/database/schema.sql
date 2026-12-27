-- Vigil Security schema (SQLite, WAL). All per-guild rows cascade from guilds.

CREATE TABLE IF NOT EXISTS guilds (
    guild_id INTEGER PRIMARY KEY,
    prefix TEXT NOT NULL DEFAULT ',',
    theme_color INTEGER NOT NULL DEFAULT 16766720,
    log_channel_id INTEGER,
    mod_log_channel_id INTEGER,
    jail_role_id INTEGER,
    jail_channel_id INTEGER,
    mute_role_id INTEGER,
    dm_owner_on_actions INTEGER NOT NULL DEFAULT 1,
    bypass_above_bot INTEGER NOT NULL DEFAULT 1,
    bypass_administrators INTEGER NOT NULL DEFAULT 1,
    bypass_whitelist INTEGER NOT NULL DEFAULT 1,
    antiraid_json TEXT NOT NULL DEFAULT '{}',
    automod_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    removed_at INTEGER
);

CREATE TABLE IF NOT EXISTS action_configs (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    action_key TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    threshold INTEGER NOT NULL DEFAULT 5,
    window_seconds INTEGER NOT NULL DEFAULT 600,
    punishment TEXT NOT NULL DEFAULT 'ban',
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, action_key)
);

CREATE TABLE IF NOT EXISTS whitelist_entries (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    target_type TEXT NOT NULL CHECK (target_type IN ('user', 'role', 'bot')),
    target_id INTEGER NOT NULL,
    added_by INTEGER NOT NULL,
    note TEXT,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS idx_whitelist_guild ON whitelist_entries(guild_id);

CREATE TABLE IF NOT EXISTS command_grants (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    command_key TEXT NOT NULL,
    target_type TEXT NOT NULL CHECK (target_type IN ('user', 'role')),
    target_id INTEGER NOT NULL,
    unlimited INTEGER NOT NULL DEFAULT 0,
    added_by INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, command_key, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS idx_grants_guild ON command_grants(guild_id);

CREATE TABLE IF NOT EXISTS command_settings (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    command_key TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, command_key)
);


CREATE TABLE IF NOT EXISTS moderation_cases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    target_id INTEGER,
    moderator_id INTEGER NOT NULL,
    reason TEXT,
    duration_seconds INTEGER,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cases_guild ON moderation_cases(guild_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_cases_target ON moderation_cases(guild_id, target_id, id DESC);

CREATE TABLE IF NOT EXISTS warnings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    moderator_id INTEGER NOT NULL,
    reason TEXT NOT NULL,
    case_id INTEGER,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_warnings_user ON warnings(guild_id, user_id, id DESC);

CREATE TABLE IF NOT EXISTS jail_records (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    role_ids_json TEXT NOT NULL DEFAULT '[]',
    jailed_by INTEGER NOT NULL,
    reason TEXT,
    jailed_at INTEGER NOT NULL,
    expires_at INTEGER,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_jail_expiry ON jail_records(expires_at);

CREATE TABLE IF NOT EXISTS mute_records (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    muted_by INTEGER NOT NULL,
    reason TEXT,
    muted_at INTEGER NOT NULL,
    expires_at INTEGER,
    PRIMARY KEY (guild_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_mute_expiry ON mute_records(expires_at);

CREATE TABLE IF NOT EXISTS lockdown_states (
    guild_id INTEGER NOT NULL REFERENCES guilds(guild_id) ON DELETE CASCADE,
    channel_id INTEGER NOT NULL,
    previous_overwrite_json TEXT,
    locked_by INTEGER NOT NULL,
    reason TEXT,
    locked_at INTEGER NOT NULL,
    expires_at INTEGER,
    PRIMARY KEY (guild_id, channel_id)
);
CREATE INDEX IF NOT EXISTS idx_lockdown_expiry ON lockdown_states(expires_at);
