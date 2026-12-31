# 08 - Carrinho (`cart`)

## Modelos

### `Cart`

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `OneToOneField(User)` | `related_name='cart'` |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

### `CartItem`

| Campo | Tipo | Notas |
|---|---|---|
| `cart` | `ForeignKey(Cart)` | `related_name='items'` |
| `product` | `ForeignKey(Product)` | `on_delete=PROTECT` |
| `quantity` | `PositiveIntegerField` | Padrão 1 |

Constraints:
- `unique_product_per_cart`: um produto aparece no máximo uma vez por carrinho
- `cart_item_quantity_gt_zero`: `quantity > 0`

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/cart/` | Retorna o carrinho do usuário logado | Autenticado |
| `POST` | `/api/cart/items/` | Adiciona/atualiza item no carrinho | Autenticado |
| `PATCH` | `/api/cart/items/{item_id}/` | Altera a quantidade de um item | Autenticado |
| `DELETE` | `/api/cart/items/{item_id}/` | Remove um item do carrinho | Autenticado |

## Adicionar item (`POST /api/cart/items/`)

Corpo: `{ "product_id": <int>, "quantity": <int> }` (quantidade padrão 1, mínimo 1).

O fluxo é executado dentro de `transaction.atomic()` com bloqueio de linha:

1. Cria ou recupera o carrinho do usuário (`get_or_create`).
2. Bloqueia o carrinho com `select_for_update()`.
3. Bloqueia o produto com `select_for_update()`, verificando que está ativo e que a loja está ativa.
4. Se o item já existe no carrinho, soma a quantidade.
5. Verifica que a quantidade total não excede o estoque do produto; caso exceda, retorna `400`.
6. Salva a quantidade e atualiza `updated_at` do carrinho.

Retorna `201` se o item foi criado, `200` se já existia.

## Atualizar item (`PATCH /api/cart/items/{item_id}/`)

Corpo: `{ "quantity": <int> }` (mínimo 1).

Bloqueia carrinho e item com `select_for_update()`, valida estoque do produto e atualiza a
quantidade. Retorna `200` com o carrinho serializado.

## Remover item (`DELETE /api/cart/items/{item_id}/`)

Remove o item do carrinho dentro de uma transação com bloqueio de linha. Retorna `204 No Content`.

## Serialização

O carrinho é serializado com seus itens aninhados (`CartItemSerializer`), cada item contendo o
produto completo (`ProductSerializer`). Todos os campos são somente leitura via API (as mutações
acontecem pelos endpoints dedicados).
