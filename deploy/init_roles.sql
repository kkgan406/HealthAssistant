\getenv app_password HEALTHASSIST_COMPOSE_APP_PASSWORD
\getenv reader_password HEALTHASSIST_COMPOSE_READER_PASSWORD

CREATE ROLE healthassist_app LOGIN PASSWORD :'app_password';
CREATE ROLE healthassist_order_reader LOGIN PASSWORD :'reader_password';
