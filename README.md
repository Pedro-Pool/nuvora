# Nuvora — API de E-commerce

API REST para uma plataforma de e-commerce construída com Django, Django REST Framework e PostgreSQL.
Inclui autenticação de usuários (JWT), lojas, produtos e categorias, carrinho de compras, pedidos,
pagamentos via Asaas (checkout + webhooks com idempotência e reconciliação) e avaliações de produtos.

## Funcionalidades

- **Autenticação**: cadastro/login por e-mail, tokens JWT (acesso de 15 min + refresh de 1 dia),
  rotação e invalidação de refresh token, redefinição de senha por e-mail e limite de taxa
  (rate limiting) por escopo.
- **Lojas**: cada usuário pode ter uma loja; produtos pertencem a uma loja ativa.
- **Produtos e categorias**: listagem pública com busca, ordenação e filtro de faixa de preço;
  criação de categorias apenas para administradores.
- **Carrinho**: carrinho autenticado com verificação de estoque e bloqueio de linha (row lock)
  sob concorrência.
- **Pedidos**: criação de pedido a partir do carrinho (estoque decrementado de forma atômica),
  listagem/recuperação dos próprios pedidos e cancelamento de pedidos pendentes/confirmados
  (estoque restaurado).
- **Pagamentos**: criação de checkout Asaas por meio de um worker Celery com fila de saída
  (outbox) e locação/lock, tratamento de webhook (idempotente, com verificação de valor,
  itens e pedido), sugestões automáticas de reconciliação e reconciliação manual no admin
  para casos extremos (checkouts atrasados/desconhecidos).
- **Avaliações**: usuários autenticados podem avaliar produtos de pedidos entregues (uma
  avaliação por usuário/produto).
- **Documentação da API**: esquema OpenAPI 3.0 em `/api/schema/`, Swagger UI em `/api/docs/`
  e ReDoc em `/api/redoc/`.
- **Operações**: verificação de saúde em `/health/`, Celery worker + beat, PostgreSQL + Redis.

## Pilha de tecnologia

- Django 6.1, Django REST Framework 3.18, djangorestframework-simplejwt
- PostgreSQL (psycopg), Redis, Celery, gunicorn
- drf-spectacular (OpenAPI/Swagger), django-cors-headers, python-decouple, requests

## Estrutura do projeto

```
config/          Configurações Django, URLs, app Celery, verificação de saúde
users/           Autenticação (JWT), perfis, redefinição de senha
stores/          Propriedade de lojas (uma por usuário)
products/        Produtos e categorias (busca, ordenação, filtros)
cart/            Carrinho de compras com verificação de estoque
orders/          Ciclo de vida do pedido (criar, listar, recuperar, cancelar, restaurar estoque)
payments/        Checkout Asaas, webhooks, fila de saída (outbox) worker, reconciliação
reviews/         Avaliações de produtos (apenas pedidos entregues)
```

## Requisitos

- Python 3.12
- Banco de dados PostgreSQL
- Redis (broker/cache do Celery)

As dependências Python estão fixadas em `requirements.txt`; stubs de tipo para desenvolvimento
estão em `requirements-dev.txt`.

## Instalação local

```bash
# 1. Crie e ative um ambiente virtual
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Instale as dependências
pip install -r requirements.txt

# 3. Configure o ambiente
cp .env.example .env
# Edite o .env: defina SECRET_KEY, credenciais do banco de dados, chaves da Asaas
# sandbox e configurações de e-mail. Nunca commite o .env (ele está no .gitignore e deve
# conter segredos reais apenas localmente).

# 4. Prepare o banco de dados
python manage.py migrate

# 5. Inicie o servidor de desenvolvimento
python manage.py runserver
```

A API fica disponível em `http://127.0.0.1:8000/api/` com o esquema OpenAPI em
`/api/schema/` e o Swagger UI em `/api/docs/`.

## Docker

O `docker-compose.yml` executa Redis, a API, um worker Celery e o Celery beat.
O projeto se conecta a um PostgreSQL externo (configurado via `DB_HOST`, padrão
`host.docker.internal`) — adicione um serviço `postgres` ao compose se quiser a pilha
completa localmente.

```bash
docker compose up --build
```

O serviço `api` do compose monta o repositório e roda com `--reload` para desenvolvimento.

## Variáveis de ambiente

| Variável | Exemplo | Notas |
|---|---|---|
| `SECRET_KEY` | `mude-em-producao` | Obrigatória, sem padrão |
| `DEBUG` | `True` | Padrão `False` |
| `ENVIRONMENT` | `development` | Deve ser `development` ou `production` |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` | Obrigatório explicitamente em produção |
| `CSRF_TRUSTED_ORIGINS` | `http://localhost:8000` | Separado por vírgula |
| `DB_*` | `DB_NAME=nuvora` | Conexão com PostgreSQL |
| `REDIS_URL`, `REDIS_CACHE_URL` | `redis://127.0.0.1:6379/0` | Broker do Celery / cache |
| `ASAAS_API_KEY`, `ASAAS_WEBHOOK_TOKEN`, … | valores sandbox | Integração sandbox da Asaas |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:3000` | Origens de navegador permitidas (vazio = nenhuma) |
| `EMAIL_*` | configurações SMTP | E-mails de redefinição de senha / boas-vindas |

Veja `.env.example` para um modelo completo com valores de exemplo (placeholders).

## Autenticação

Os endpoints usam JWT (`Bearer <access_token>`). Obtenha um par em `/api/auth/login/`,
atualize em `/api/auth/refresh/` e revogue em `/api/auth/logout/`. Limites de taxa se aplicam
a login (`5/min`), cadastro (`10/min`), criação de pedido (`30/min`), criação de pagamento
(`20/min`) e endpoints de redefinição de senha.

## Executar os testes

```bash
python manage.py test
```

Os testes usam a suíte `TestCase` do Django. Alguns testes de concorrência exercitam
bloqueio de linha com `select_for_update()` e exigem PostgreSQL para passar de forma confiável
(como o SQLite serializa gravações, relata "database is locked" sob threads concorrentes).

## Notas de segurança

- O `.env` contém credenciais reais e está no `.gitignore` — nunca faça commit dele. O
  `.env.example` contém apenas valores seguros de exemplo.
- As configurações de produção impõem redirecionamento HTTPS, cookies seguros/same-site e HSTS.
- CORS é fail-closed: nenhuma origem de navegador é permitida a menos que listada em
  `CORS_ALLOWED_ORIGINS`.
- O webhook da Asaas verifica um token compartilhado com comparação de tempo constante e é
  idempotente por ID do evento.

## Documentação

- Esquema OpenAPI: `/api/schema/` (também `manage.py spectacular --file schema.json`)
- Swagger UI: `/api/docs/`
- ReDoc: `/api/redoc/`
- Documentação da arquitetura: pasta `docs/` (comece por `docs/01-introducao.md`)
