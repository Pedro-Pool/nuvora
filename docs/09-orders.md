# 09 - Pedidos (`orders`)

## Modelos

### `Order`

| Campo | Tipo | Notas |
|---|---|---|
| `user` | `ForeignKey(User)` | `related_name='orders'` |
| `status` | `CharField(20)` | Choices: pending, confirmed, processing, shipped, delivered, canceled |
| `total_amount` | `DecimalField(12, 2)` | Constraint `total_amount > 0` |
| `created_at` / `updated_at` | `DateTimeField` | `auto_now_add` / `auto_now` |

### `OrderItem`

| Campo | Tipo | Notas |
|---|---|---|
| `order` | `ForeignKey(Order)` | `related_name='items'` |
| `product` | `ForeignKey(Product)` | `on_delete=PROTECT` |
| `product_name` | `CharField(255)` | Nome capturado no momento do pedido |
| `unit_price` | `DecimalField(10, 2)` | Preço capturado no momento do pedido |
| `quantity` | `PositiveIntegerField` | Constraint `quantity > 0` |

Propriedade `subtotal`: `quantity * unit_price`.

## Endpoints

| Método | Caminho | Descrição | Permissão |
|---|---|---|---|
| `GET` | `/api/orders/` | Lista os pedidos do usuário logado | Autenticado (throttled) |
| `POST` | `/api/orders/` | Cria um pedido a partir do carrinho | Autenticado (throttled) |
| `GET` | `/api/orders/{order_id}/` | Detalhe de um pedido | Autenticado |
| `POST` | `/api/orders/{order_id}/cancel/` | Cancela um pedido | Autenticado |

## Criação de pedido (`POST /api/orders/`)

Executado dentro de `transaction.atomic()` com bloqueio de linha:

1. Recupera o carrinho do usuário (`select_for_update`). Se não existir, retorna `404`.
2. Recupera os itens do carrinho (`select_for_update`, ordenados por `product_id`).
3. Rejeita carrinho vazio (`400`).
4. Para cada item, bloqueia o produto (`select_for_update`) e verifica que está ativo e que a loja
   está ativa; verifica estoque suficiente (`item.quantity <= product.stock`).
5. Calcula o total: soma de `price * quantity` de todos os itens.
6. Cria o `Order` com `total_amount`.
7. Para cada item, cria o `OrderItem` (capturando `product_name`, `unit_price`, `quantity`) e
   decrementa o estoque do produto.
8. Limpa todos os itens do carrinho.

Retorna `201 Created` com o pedido serializado.

## Listagem e detalhe

A listagem retorna apenas pedidos do usuário autenticado, ordenados por `-created_at`, com itens
précarregados (`prefetch_related`). O detalhe exige que o pedido pertença ao usuário logado; caso
contrário, retorna `404`.

## Cancelamento (`POST /api/orders/{order_id}/cancel/`)

Permitido apenas para pedidos com status `pending` ou `confirmed`.

Dentro de uma transação com bloqueio:

1. Bloqueia o pedido (`select_for_update`).
2. Se houver um pagamento `approved`, retorna `409` ("requer reembolso").
3. Bloqueia os pagamentos do pedido; pagamentos `pending` são marcados como `canceled`.
4. Restaura o estoque de cada produto (`product.stock += item.quantity`).
5. Define o status do pedido como `canceled`.

Retorna `200` com o pedido serializado.

## Rate limiting

Criação de pedido: 30 requisições por minuto (throttle scoped `order_create`).

## Admin

O admin registra `Order` com listagem (`id`, `user`, `status`, `total_amount`, `created_at`),
filtros por `status` e `created_at`, busca por `user__email` e `id`, e inline de `OrderItem`
(somente leitura). Exclusão de pedidos está desabilitada.
