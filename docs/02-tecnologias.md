# 02 - Tecnologias

## Pilha de produção

| Componente | Versão | Uso |
|---|---|---|
| Python | 3.12 | Linguagem |
| Django | 6.1.4 | Framework web e ORM |
| Django REST Framework | 3.18.3 | APIs REST, serializadores, paginação, throttling |
| djangorestframework-simplejwt | 5.5.1 | Autenticação JWT (access/refresh, rotação, blacklist) |
| drf-spectacular | 0.30.0 | Esquema OpenAPI 3.0, Swagger UI e ReDoc |
| django-cors-headers | 4.9.0 | Controle de origens CORS (fail-closed) |
| psycopg[binary] | 3.3.6 | Driver PostgreSQL |
| Redis | 8.2.1 (cliente Python) | Broker e cache do Celery |
| Celery | 5.7.0 | Tarefas assíncronas (checkout Asaas, dispatcher da outbox) |
| requests | 2.34.2 | Chamadas HTTP à API da Asaas |
| gunicorn | 27.0.1 | Servidor WSGI em produção |
| python-decouple | 3.8 | Leitura de variáveis de ambiente |

## Dependências de desenvolvimento (`requirements-dev.txt`)

- `django-stubs` e `django-stubs-ext` — tipos estáticos para Django
- `djangorestframework-stubs` — tipos para DRF
- `types-PyYAML` — tipos para PyYAML

## Infraestrutura (`docker-compose.yml`)

- **redis**: `redis:8-alpine` com persistência AOF e healthcheck
- **api**: imagem construída a partir do `Dockerfile`, expõe a porta 8000, depende do Redis
- **worker**: Celery worker (`celery -A config worker`)
- **beat**: Celery beat (`celery -A config beat`) com agenda persistida em volume

O `Dockerfile` roda como usuário não-root (`app`) e expõe a porta 8000.

O PostgreSQL não é um serviço do compose: a aplicação se conecta a um banco externo
(configurado via `DB_HOST`, padrão `host.docker.internal`).
