# 06 - Lojas (`stores`)

## Modelo

Uma loja pertence a um único usuário (`OneToOneField` com `User`, `related_name='stores'`).

| Campo | Tipo | Notas |
|---|---|---|
| `owner` | `OneToOneField(User)` | Dono da loja |
| `name` | `CharField(150)` | Nome da loja |
| `description` | `TextField` | Opcional |
| `is_active` | `BooleanField` | Padrão `True` |
| `created_at` | `DateTimeField` | `auto_now_add` |

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `POST` | `/api/stores/` | Cria uma loja para o usuário logado | Autenticado |
| `GET` | `/api/stores/me/` | Retorna a loja do usuário logado | Autenticado |

## Regras de negócio

- Um usuário pode ter **no máximo uma loja**. Tentar criar uma segunda retorna erro
  `400` ("You already have a store.").
- A criação é feita dentro de uma transação atômica para evitar condições de corrida.
- Apenas lojas ativas (`is_active = True`) podem criar produtos (verificado no app `products`).
- Os campos `id`, `is_active` e `created_at` são somente leitura via API.

## Admin

A loja não está registrada no admin Django por padrão (arquivo `admin.py` vazio).
