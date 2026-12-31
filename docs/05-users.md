# 05 - Usuários (`users`)

## Modelo

O modelo `User` estende `AbstractBaseUser` e `PermissionsMixin`, usando **e-mail como campo de
autenticação** (`USERNAME_FIELD = 'email'`). Campos obrigatórios: `email`, `first_name`,
`last_name`.

## Autenticação (JWT)

A API usa `djangorestframework-simplejwt`:

- **Access token**: 15 minutos
- **Refresh token**: 1 dia
- **Rotação de refresh tokens**: ativada
- **Blacklist após rotação**: ativada

O backend de autenticação padrão do REST Framework é apenas `JWTAuthentication`.

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `POST` | `/api/auth/register/` | Cadastro de novo usuário | Qualquer um (throttled) |
| `POST` | `/api/auth/login/` | Obtém par access/refresh (JWT) | Qualquer um (throttled) |
| `POST` | `/api/auth/refresh/` | Renova o access token | Qualquer um |
| `POST` | `/api/auth/logout/` | Invalida o refresh token | Autenticado |
| `GET` | `/api/users/me/` | Dados do usuário logado | Autenticado |
| `POST` | `/api/auth/password-reset/` | Solicita redefinição de senha | Qualquer um (throttled) |
| `POST` | `/api/auth/password-reset/confirm/` | Confirma redefinição com uid + token | Qualquer um (throttled) |

## Cadastro

O corpo da requisição deve conter `email`, `first_name`, `last_name` e `password` (mínimo 8
caracteres). A senha é validada com os validadores padrão do Django (similaridade, comprimento
mínimo, senhas comuns, numérico). Após o cadastro, um e-mail de boas-vindas é enviado (falha
silenciosa se o e-mail não puder ser enviado).

## Login

Usa `TokenObtainPairView` com throttle scoped `login` (5 requisições por minuto). Retorna os tokens
`access` e `refresh`.

## Redefinição de senha

1. `password-reset`: aceita um e-mail; se o usuário existir, gera um token de uso único válido por 1
   hora e envia por e-mail com uid + token. A resposta **não revela se o e-mail está cadastrado**.
2. `password-reset/confirm`: valida uid e token, define a nova senha (passando novamente pelos
   validadores de senha do Django).

## Rate limiting (usuários)

- `login`: 5/minuto
- `registration`: 10/minuto
- `password_reset`: 3/hora
- `password_reset_confirm`: 5/hora

## Admin

O `UserAdmin` exibe `id`, `email`, `first_name`, `last_name`, `is_active`, `is_staff`,
`is_superuser`, com filtros e busca por e-mail/nome. `last_login` é somente leitura.
