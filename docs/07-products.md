# 07 - Produtos e Categorias (`products`)

## Modelos

### `Category`

| Campo | Tipo | Notas |
|---|---|---|
| `name` | `CharField(100)` | Único |
| `description` | `TextField` | Opcional |
| `created_at` | `DateTimeField` | `auto_now_add` |

### `Product`

| Campo | Tipo | Notas |
|---|---|---|
| `store` | `ForeignKey(Store)` | `on_delete=CASCADE` |
| `category` | `ForeignKey(Category)` | `on_delete=PROTECT`, opcional |
| `name` | `CharField(200)` | |
| `description` | `TextField` | Opcional |
| `price` | `DecimalField(10, 2)` | Constraint `price > 0` |
| `stock` | `PositiveIntegerField` | Padrão 0 |
| `is_active` | `BooleanField` | Padrão `True` |
| `created_at` | `DateTimeField` | `auto_now_add` |

## Endpoints — Produtos

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/products/` | Lista produtos ativos de lojas ativas | Qualquer um |
| `POST` | `/api/products/` | Cria produto (vinculado à loja do usuário) | Autenticado |
| `GET` | `/api/products/{id}/` | Detalhe de um produto ativo | Qualquer um |
| `PUT/PATCH` | `/api/products/{id}/` | Atualiza produto (apenas o dono da loja) | Autenticado |
| `DELETE` | `/api/products/{id}/` | Soft delete (marca `is_active = False`) | Autenticado |

### Filtros e busca (listagem)

- `?search=` — busca por `name` e `description`
- `?ordering=` — ordena por `price`, `created_at`, `name`
- `?category=` — filtra por ID da categoria
- `?min_price=` / `?max_price=` — faixa de preço (validadas como não-negativas)

O queryset padrão filtra `is_active=True` e `store__is_active=True`, ordenado por
`-created_at`.

## Criação de produto

Ao criar, o sistema busca a loja do usuário autenticado (`Store.objects.get(owner=user)`). Se a
loja não existir ou estiver inativa, retorna erro. O campo `store` é definido automaticamente e é
somente leitura no serializador.

## Endpoints — Categorias

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/categories/` | Lista todas as categorias | Qualquer um |
| `POST` | `/api/categories/` | Cria categoria | Apenas admin |
| `GET` | `/api/categories/{id}/` | Detalhe da categoria | Qualquer um |

A criação de categoria é restrita a usuários staff (`IsAdminUser`). Listagem e detalhe são públicas.

## Admin

Os modelos `Product` e `Category` não estão registrados no admin Django por padrão.
