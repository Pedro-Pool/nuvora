# 01 - Introdução

A **API Nuvora** é uma API REST de e-commerce construída com Django, Django REST Framework e
PostgreSQL. Ela expõe os endpoints necessários para operar uma loja online: cadastro e autenticação
de clientes, catálogo de produtos, carrinho de compras, pedidos, pagamentos e avaliações.

## O que a API oferece

| Área | Funcionalidades |
|---|---|
| **Usuários** | Cadastro, login/refresh/logout com JWT, redefinição de senha por e-mail, perfil do usuário logado |
| **Lojas** | Cada usuário pode ser dono de uma loja; produtos pertencem a uma loja ativa |
| **Produtos e categorias** | Catálogo público com busca, ordenação e filtro de faixa de preço |
| **Carrinho** | Carrinho autenticado com controle de estoque e bloqueio de linha sob concorrência |
| **Pedidos** | Criação a partir do carrinho (estoque decrementado de forma atômica), listagem, detalhe e cancelamento |
| **Pagamentos** | Checkout via Asaas, webhooks idempotentes, fila de saída (outbox) e reconciliação |
| **Avaliações** | Usuários autenticados avaliam produtos de pedidos entregues (uma avaliação por usuário/produto) |

## Documentação da API

O esquema OpenAPI 3.0 é gerado automaticamente com drf-spectacular:

- `/api/schema/` — esquema OpenAPI JSON
- `/api/docs/` — interface Swagger UI
- `/api/redoc/` — interface ReDoc

## Começando rapidamente

```bash
# 1. Crie e ative o ambiente virtual
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Instale as dependências
pip install -r requirements.txt

# 3. Configure o ambiente
cp .env.example .env
# Edite o .env com SECRET_KEY, banco de dados, chaves da Asaas e e-mail

# 4. Prepare o banco de dados
python manage.py migrate

# 5. Inicie o servidor
python manage.py runserver
```

A API fica disponível em `http://127.0.0.1:8000/api/`.

## Testes

```bash
python manage.py test
```

Alguns testes de concorrência exigem PostgreSQL para passar de forma confiável (SQLite serializa
gravações e reporta "database is locked" sob threads concorrentes).
