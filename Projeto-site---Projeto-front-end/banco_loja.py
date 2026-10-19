"""
Funções de banco usadas pela loja (visão do cliente).

Ficam num módulo separado para não mexer no seu banco.py. Ajuste só as
constantes abaixo para bater com o seu banco.

SUPOSIÇÕES:
  produtos     (id_produto, nome_produto, descricao, preco, estoque, imagem)
  clientes     (id_cliente, nome_cliente, telefone, cpf, cep, endereco)
  pedidos      (id_pedido, cliente_id, data_pedido, status, valor_total)
  itens_pedido (id_item, pedido_id, produto_id, quantidade, preco_unitario, desconto)
"""
import sqlite3
from datetime import datetime

DB_PATH = "banco.db"            # <- mesmo arquivo que o banco.py usa
T_PRODUTOS = "produtos"
T_CLIENTES = "clientes"
T_PEDIDOS = "pedidos"
T_ITENS = "itens_pedido"


def _conectar():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def finalizar_compra(dados, itens):
    """
    Cria cliente (se o CPF for novo), pedido, itens e baixa o estoque,
    tudo numa única transação. Os preços e o total vêm do banco, nunca do formulário.

    dados: dict com nome_cliente, telefone, cpf, cep, endereco
    itens: lista de (id_produto, quantidade)
    Devolve o id do pedido. Levanta ValueError se faltar estoque.
    """
    conn = _conectar()
    try:
        conn.execute("BEGIN")

        cliente = conn.execute(
            f"SELECT id_cliente FROM {T_CLIENTES} WHERE cpf = ?", (dados["cpf"],)
        ).fetchone()

        if cliente:
            id_cliente = cliente["id_cliente"]
            conn.execute(
                f"UPDATE {T_CLIENTES} SET nome_cliente=?, telefone=?, cep=?, endereco=? "
                "WHERE id_cliente=?",
                (dados["nome_cliente"], dados["telefone"], dados["cep"],
                 dados["endereco"], id_cliente),
            )
        else:
            id_cliente = conn.execute(
                f"INSERT INTO {T_CLIENTES} (nome_cliente, telefone, cpf, cep, endereco) "
                "VALUES (?, ?, ?, ?, ?)",
                (dados["nome_cliente"], dados["telefone"], dados["cpf"],
                 dados["cep"], dados["endereco"]),
            ).lastrowid

        linhas, total = [], 0.0
        for id_produto, quantidade in itens:
            p = conn.execute(
                f"SELECT * FROM {T_PRODUTOS} WHERE id_produto = ?", (id_produto,)
            ).fetchone()
            if p is None:
                raise ValueError("Um dos produtos do carrinho não existe mais.")
            if quantidade > p["estoque"]:
                raise ValueError(
                    f"Estoque insuficiente para {p['nome_produto']} "
                    f"(restam {p['estoque']})."
                )
            linhas.append((p["id_produto"], quantidade, p["preco"]))
            total += p["preco"] * quantidade

        id_pedido = conn.execute(
            f"INSERT INTO {T_PEDIDOS} (cliente_id, data_pedido, status, valor_total) "
            "VALUES (?, ?, ?, ?)",
            (id_cliente, datetime.now().strftime("%d/%m/%Y %H:%M"), "Pendente", total),
        ).lastrowid

        for id_produto, quantidade, preco in linhas:
            conn.execute(
                f"INSERT INTO {T_ITENS} (pedido_id, produto_id, quantidade, preco_unitario, desconto) "
                "VALUES (?, ?, ?, ?, 0)",
                (id_pedido, id_produto, quantidade, preco),
            )
            conn.execute(
                f"UPDATE {T_PRODUTOS} SET estoque = estoque - ? WHERE id_produto = ?",
                (quantidade, id_produto),
            )

        conn.commit()
        return id_pedido
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def listar_pedidos_por_cpf(cpf):
    conn = _conectar()
    try:
        return conn.execute(
            f"SELECT p.* FROM {T_PEDIDOS} p "
            f"JOIN {T_CLIENTES} c ON c.id_cliente = p.cliente_id "
            "WHERE c.cpf = ? ORDER BY p.id_pedido DESC",
            (cpf,),
        ).fetchall()
    finally:
        conn.close()


def buscar_pedido_do_cliente(id_pedido, cpf):
    """Só devolve o pedido se ele pertencer ao CPF informado."""
    conn = _conectar()
    try:
        return conn.execute(
            f"SELECT p.* FROM {T_PEDIDOS} p "
            f"JOIN {T_CLIENTES} c ON c.id_cliente = p.cliente_id "
            "WHERE p.id_pedido = ? AND c.cpf = ?",
            (id_pedido, cpf),
        ).fetchone()
    finally:
        conn.close()


def listar_itens_com_nome(id_pedido):
    conn = _conectar()
    try:
        return conn.execute(
            f"SELECT i.*, pr.nome_produto FROM {T_ITENS} i "
            f"LEFT JOIN {T_PRODUTOS} pr ON pr.id_produto = i.produto_id "
            "WHERE i.pedido_id = ?",
            (id_pedido,),
        ).fetchall()
    finally:
        conn.close()