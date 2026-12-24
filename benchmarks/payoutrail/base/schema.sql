CREATE TABLE accounts (
    id uuid PRIMARY KEY,
    funded integer NOT NULL,
    available integer NOT NULL,
    reserved integer NOT NULL DEFAULT 0,
    spent integer NOT NULL DEFAULT 0
);

CREATE TABLE payouts (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id),
    amount integer NOT NULL,
    fee integer NOT NULL,
    mode integer NOT NULL,
    status text NOT NULL DEFAULT 'Pending'
);
