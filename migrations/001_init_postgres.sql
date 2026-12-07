-- Фізична схема бази даних системи «Особиста бухгалтерія» (PostgreSQL 16, 3НФ)
CREATE TABLE IF NOT EXISTS families (
    id SERIAL PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    family_id INTEGER REFERENCES families(id) ON DELETE SET NULL,
    full_name VARCHAR(120) NOT NULL,
    username VARCHAR(100) UNIQUE NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'family_member',
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS categories (
    id SERIAL PRIMARY KEY,
    parent_id INTEGER REFERENCES categories(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    category_type VARCHAR(20) NOT NULL CHECK (category_type IN ('income', 'expense'))
);

CREATE TABLE IF NOT EXISTS accounts (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    account_type VARCHAR(20) NOT NULL CHECK (account_type IN ('cash', 'card', 'deposit', 'credit')),
    balance NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    currency VARCHAR(10) NOT NULL DEFAULT 'UAH',
    state VARCHAR(20) NOT NULL DEFAULT 'active' CHECK (state IN ('active', 'frozen', 'closed')),
    interest_rate NUMERIC(6,2) NOT NULL DEFAULT 0.00,
    term_months INTEGER NOT NULL DEFAULT 0,
    capitalization BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS recurring_templates (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category_id INTEGER NOT NULL REFERENCES categories(id),
    tx_type VARCHAR(20) NOT NULL CHECK (tx_type IN ('income', 'expense')),
    amount NUMERIC(14,2) NOT NULL,
    currency VARCHAR(10) NOT NULL DEFAULT 'UAH',
    description VARCHAR(255) NOT NULL DEFAULT '',
    periodicity VARCHAR(20) NOT NULL CHECK (periodicity IN ('daily', 'weekly', 'monthly', 'yearly')),
    next_date DATE NOT NULL,
    end_date DATE NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS transactions (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    category_id INTEGER REFERENCES categories(id),
    transfer_account_id INTEGER REFERENCES accounts(id),
    template_id INTEGER REFERENCES recurring_templates(id) ON DELETE SET NULL,
    tx_type VARCHAR(20) NOT NULL CHECK (tx_type IN ('income', 'expense', 'transfer')),
    amount NUMERIC(14,2) NOT NULL,
    commission NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    tx_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    description VARCHAR(255) NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS receipt_scans (
    id SERIAL PRIMARY KEY,
    transaction_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL,
    file_path VARCHAR(255) NOT NULL,
    merchant VARCHAR(120) NOT NULL DEFAULT '',
    total_sum NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    raw_text TEXT NOT NULL DEFAULT '',
    parsed_data JSONB NOT NULL DEFAULT '{}'::jsonb
);

CREATE TABLE IF NOT EXISTS shared_funds (
    id SERIAL PRIMARY KEY,
    family_id INTEGER NOT NULL REFERENCES families(id) ON DELETE CASCADE,
    name VARCHAR(100) NOT NULL,
    target_amount NUMERIC(14,2) NOT NULL,
    current_amount NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    deadline DATE NULL,
    state VARCHAR(20) NOT NULL DEFAULT 'accumulating'
        CHECK (state IN ('accumulating', 'goal_reached', 'closed'))
);

CREATE TABLE IF NOT EXISTS fund_contributions (
    id SERIAL PRIMARY KEY,
    fund_id INTEGER NOT NULL REFERENCES shared_funds(id) ON DELETE CASCADE,
    account_id INTEGER NOT NULL REFERENCES accounts(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    direction VARCHAR(20) NOT NULL DEFAULT 'deposit' CHECK (direction IN ('deposit', 'withdraw')),
    amount NUMERIC(14,2) NOT NULL,
    contribution_date TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS interest_accruals (
    id SERIAL PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    period_month VARCHAR(7) NOT NULL,
    days INTEGER NOT NULL DEFAULT 30,
    calculated_amount NUMERIC(14,2) NOT NULL,
    bank_amount NUMERIC(14,2) NOT NULL,
    discrepancy NUMERIC(14,2) NOT NULL DEFAULT 0.00,
    is_discrepant BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS exchange_rates (
    currency VARCHAR(10) PRIMARY KEY,
    rate_to_uah NUMERIC(14,4) NOT NULL,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

INSERT INTO exchange_rates (currency, rate_to_uah) VALUES
    ('UAH', 1.0000),
    ('USD', 41.5000),
    ('EUR', 44.2000)
ON CONFLICT (currency) DO NOTHING;

-- B-tree індекси для оптимізації пошуку та аналітики
CREATE INDEX IF NOT EXISTS idx_transactions_acc_date ON transactions (account_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_transactions_cat_date ON transactions (category_id, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_accounts_user ON accounts (user_id);
CREATE INDEX IF NOT EXISTS idx_fund_contrib_fund ON fund_contributions (fund_id);
CREATE INDEX IF NOT EXISTS idx_interest_acc_period ON interest_accruals (account_id, period_month);
