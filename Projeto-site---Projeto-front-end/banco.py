import os
import sqlite3
from contextlib import contextmanager


# Mantém o banco na pasta deste arquivo.
PASTA_PROJETO = os.path.dirname(os.path.abspath(__file__))
NOME_BANCO = os.path.join(PASTA_PROJETO, "loja.db")


# ==================================================
# CONEXÃO COM O BANCO DE DADOS
# ==================================================

def conectar():
    banco = sqlite3.connect(NOME_BANCO, timeout=10)
    banco.row_factory = sqlite3.Row
    banco.execute("PRAGMA foreign_keys = ON")
    return banco


@contextmanager
def conexao_segura():
    banco = conectar()

    try:
        yield banco
        banco.commit()
    except Exception:
        banco.rollback()
        raise
    finally:
        banco.close()


# ==================================================
# CRIAR AS TABELAS E ATUALIZAR BANCOS ANTIGOS
# ==================================================

def criar_banco():
    with conexao_segura() as banco:
        banco.executescript("""
            CREATE TABLE IF NOT EXISTS categorias (
                id_categoria INTEGER PRIMARY KEY AUTOINCREMENT,
                nome_categoria TEXT NOT NULL UNIQUE COLLATE NOCASE
            );

            CREATE TABLE IF NOT EXISTS produtos (
                id_produto INTEGER PRIMARY KEY AUTOINCREMENT,
                nome_produto TEXT NOT NULL,
                descricao TEXT,
                preco REAL NOT NULL,
                estoque INTEGER NOT NULL,
                imagem TEXT,
                ativo INTEGER NOT NULL DEFAULT 1,
                mais_vendido INTEGER NOT NULL DEFAULT 0,
                preco_promocional REAL DEFAULT NULL,
                categoria_id INTEGER,
                FOREIGN KEY (categoria_id)
                    REFERENCES categorias (id_categoria)
                    ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS clientes (
                id_cliente INTEGER PRIMARY KEY AUTOINCREMENT,
                nome_cliente TEXT NOT NULL,
                cpf TEXT NOT NULL UNIQUE,
                telefone TEXT NOT NULL,
                endereco TEXT NOT NULL,
                cep TEXT NOT NULL,
                email TEXT
            );

            CREATE TABLE IF NOT EXISTS pedido (
                id_pedido INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL,
                data_pedido TEXT NOT NULL,
                status TEXT NOT NULL,
                valor_total REAL NOT NULL,
                valor_frete REAL NOT NULL DEFAULT 0,
                FOREIGN KEY (cliente_id)
                    REFERENCES clientes (id_cliente)
            );

            CREATE TABLE IF NOT EXISTS itens_pedidos (
                id_item INTEGER PRIMARY KEY AUTOINCREMENT,
                pedido_id INTEGER NOT NULL,
                produto_id INTEGER NOT NULL,
                quantidade INTEGER NOT NULL,
                preco_unitario REAL NOT NULL,
                desconto REAL NOT NULL,
                FOREIGN KEY (pedido_id)
                    REFERENCES pedido (id_pedido),
                FOREIGN KEY (produto_id)
                    REFERENCES produtos (id_produto)
            );

            CREATE TABLE IF NOT EXISTS combos (
                id_combo INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                descricao TEXT,
                preco REAL NOT NULL,
                imagem TEXT,
                ativo INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS combo_itens (
                combo_id INTEGER NOT NULL,
                produto_id INTEGER NOT NULL,
                quantidade INTEGER NOT NULL,
                PRIMARY KEY (combo_id, produto_id),
                FOREIGN KEY (combo_id)
                    REFERENCES combos (id_combo) ON DELETE CASCADE,
                FOREIGN KEY (produto_id)
                    REFERENCES produtos (id_produto) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS configuracao (
                chave TEXT PRIMARY KEY,
                valor TEXT
            );

            CREATE TABLE IF NOT EXISTS administradores (
                id_admin INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS contas_clientes (
                id_conta INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (cliente_id)
                    REFERENCES clientes (id_cliente)
                    ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS tokens_redefinicao_senha (
                id_token INTEGER PRIMARY KEY AUTOINCREMENT,
                tipo_conta TEXT NOT NULL
                    CHECK (tipo_conta IN ('cliente', 'admin')),
                id_conta INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                criado_em TEXT NOT NULL,
                expira_em TEXT NOT NULL,
                usado_em TEXT DEFAULT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tokens_redefinicao_hash
                ON tokens_redefinicao_senha (token_hash);
        """)

        # Migrações para bancos já existentes.
        colunas = banco.execute(
            "PRAGMA table_info(produtos)"
        ).fetchall()

        nomes_colunas = {
            coluna["name"] for coluna in colunas
        }

        if "categoria_id" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN categoria_id INTEGER
                REFERENCES categorias (id_categoria)
                ON DELETE SET NULL
            """)

        if "imagem" not in nomes_colunas:
            banco.execute(
                "ALTER TABLE produtos ADD COLUMN imagem TEXT"
            )

        if "ativo" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1
            """)

        if "mais_vendido" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN mais_vendido INTEGER NOT NULL DEFAULT 0
            """)

        if "preco_promocional" not in nomes_colunas:
            banco.execute("""
                ALTER TABLE produtos
                ADD COLUMN preco_promocional REAL DEFAULT NULL
            """)

        colunas_clientes = banco.execute(
            "PRAGMA table_info(clientes)"
        ).fetchall()

        nomes_colunas_clientes = {
            coluna["name"] for coluna in colunas_clientes
        }

        if "email" not in nomes_colunas_clientes:
            banco.execute(
                "ALTER TABLE clientes ADD COLUMN email TEXT"
            )

        colunas_combos = banco.execute(
            "PRAGMA table_info(combos)"
        ).fetchall()

        nomes_colunas_combos = {
            coluna["name"] for coluna in colunas_combos
        }

        if "imagem" not in nomes_colunas_combos:
            banco.execute(
                "ALTER TABLE combos ADD COLUMN imagem TEXT"
            )

        if "ativo" not in nomes_colunas_combos:
            banco.execute("""
                ALTER TABLE combos
                ADD COLUMN ativo INTEGER NOT NULL DEFAULT 1
            """)


# ==================================================
# PRODUTOS
# ==================================================

def listar_categorias():
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT id_categoria, nome_categoria
            FROM categorias
            ORDER BY nome_categoria COLLATE NOCASE
        """).fetchall()


def buscar_categoria(id_categoria):
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT id_categoria, nome_categoria
            FROM categorias
            WHERE id_categoria = ?
        """, (id_categoria,)).fetchone()


def adicionar_categoria(nome_categoria):
    nome_categoria = (nome_categoria or "").strip()

    if not nome_categoria:
        raise ValueError("Informe o nome da categoria.")

    with conexao_segura() as banco:
        cursor = banco.execute("""
            INSERT INTO categorias (nome_categoria)
            VALUES (?)
        """, (nome_categoria,))

        return cursor.lastrowid

def listar_produtos():
    with conexao_segura() as banco:
        produtos = banco.execute("""
            SELECT
                produtos.*,
                categorias.nome_categoria
            FROM produtos
            LEFT JOIN categorias
                ON categorias.id_categoria = produtos.categoria_id
            ORDER BY produtos.id_produto DESC
        """).fetchall()

    return produtos


def listar_produtos_ativos():
    with conexao_segura() as banco:
        produtos = banco.execute("""
            SELECT *
            FROM produtos
            WHERE ativo = 1
            ORDER BY id_produto DESC
        """).fetchall()

    return produtos


def listar_mais_vendidos(limite=None):
    """Lista os produtos ativos marcados como mais vendidos."""
    with conexao_segura() as banco:
        sql = """
            SELECT *
            FROM produtos
            WHERE ativo = 1
              AND mais_vendido = 1
            ORDER BY id_produto DESC
        """

        if limite is not None:
            limite = max(0, int(limite))

            produtos = banco.execute(
                sql + " LIMIT ?",
                (limite,)
            ).fetchall()
        else:
            produtos = banco.execute(sql).fetchall()

    return produtos


def buscar_produto(id_produto):
    with conexao_segura() as banco:
        produto = banco.execute("""
            SELECT *
            FROM produtos
            WHERE id_produto = ?
        """, (id_produto,)).fetchone()

    return produto


def adicionar_produto(
    nome_produto,
    descricao,
    preco,
    estoque,
    imagem,
    categoria_id=None
):
    with conexao_segura() as banco:
        cursor = banco.execute("""
            INSERT INTO produtos (
                nome_produto,
                descricao,
                preco,
                estoque,
                imagem,
                categoria_id,
                ativo,
                mais_vendido,
                preco_promocional
            )
            VALUES (?, ?, ?, ?, ?, ?, 1, 0, NULL)
        """, (
            nome_produto,
            descricao,
            preco,
            estoque,
            imagem,
            categoria_id
        ))

        return cursor.lastrowid


def atualizar_produto(
    id_produto,
    nome_produto,
    descricao,
    preco,
    estoque,
    imagem,
    categoria_id=None
):
    # Preserva a marcação de mais vendido
    # e o preço promocional já cadastrados.
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE produtos
            SET nome_produto = ?,
                descricao = ?,
                preco = ?,
                estoque = ?,
                imagem = ?,
                categoria_id = ?
            WHERE id_produto = ?
        """, (
            nome_produto,
            descricao,
            preco,
            estoque,
            imagem,
            categoria_id,
            id_produto
        ))


def atualizar_status_produto(id_produto, novo_status):
    if novo_status not in (0, 1):
        raise ValueError("Status do produto inválido.")

    with conexao_segura() as banco:
        banco.execute("""
            UPDATE produtos
            SET ativo = ?
            WHERE id_produto = ?
        """, (novo_status, id_produto))


def atualizar_mais_vendido(id_produto, mais_vendido):
    """Marca ou desmarca um produto como mais vendido."""
    if mais_vendido not in (0, 1, False, True):
        raise ValueError("Valor de mais_vendido inválido.")

    with conexao_segura() as banco:
        cursor = banco.execute("""
            UPDATE produtos
            SET mais_vendido = ?
            WHERE id_produto = ?
        """, (int(mais_vendido), id_produto))

        return cursor.rowcount > 0


def atualizar_preco_promocional(
    id_produto,
    preco_promocional
):
    """Define o preço promocional ou remove a promoção com None."""
    if preco_promocional is not None:
        preco_promocional = float(preco_promocional)

        if preco_promocional < 0:
            raise ValueError(
                "O preço promocional não pode ser negativo."
            )

    with conexao_segura() as banco:
        cursor = banco.execute("""
            UPDATE produtos
            SET preco_promocional = ?
            WHERE id_produto = ?
        """, (preco_promocional, id_produto))

        return cursor.rowcount > 0


def excluir_produto(id_produto):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM produtos
            WHERE id_produto = ?
        """, (id_produto,))


# ==================================================
# CLIENTES
# ==================================================

def listar_clientes():
    with conexao_segura() as banco:
        clientes = banco.execute("""
            SELECT
                clientes.id_cliente,
                clientes.nome_cliente,
                clientes.cpf,
                clientes.telefone,
                clientes.endereco,
                clientes.cep,
                COALESCE(
                    clientes.email,
                    contas_clientes.email
                ) AS email
            FROM clientes
            LEFT JOIN contas_clientes
                ON contas_clientes.cliente_id = clientes.id_cliente
            ORDER BY clientes.id_cliente DESC
        """).fetchall()

    return clientes


def adicionar_cliente(
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco,
    email=None
):
    email = email.strip().lower() if email else None

    with conexao_segura() as banco:
        banco.execute("""
            INSERT INTO clientes (
                nome_cliente,
                cpf,
                telefone,
                endereco,
                cep,
                email
            )
            VALUES (?, ?, ?, ?, ?, ?)
        """, (
            nome_cliente,
            cpf,
            telefone,
            endereco,
            cep,
            email
        ))


def atualizar_cliente(
    id_cliente,
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco,
    email=None
):
    email = email.strip().lower() if email else None

    with conexao_segura() as banco:
        banco.execute("""
            UPDATE clientes
            SET nome_cliente = ?,
                telefone = ?,
                cpf = ?,
                cep = ?,
                endereco = ?,
                email = COALESCE(?, email)
            WHERE id_cliente = ?
        """, (
            nome_cliente,
            telefone,
            cpf,
            cep,
            endereco,
            email,
            id_cliente
        ))


def buscar_cliente(id_cliente):
    with conexao_segura() as banco:
        cliente = banco.execute("""
            SELECT *
            FROM clientes
            WHERE id_cliente = ?
        """, (id_cliente,)).fetchone()

    return cliente


def excluir_cliente(id_cliente):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM clientes
            WHERE id_cliente = ?
        """, (id_cliente,))


# ==================================================
# PEDIDOS
# ==================================================

# data_pedido é salva como texto "dd/mm/aaaa hh:mm". Esta expressão a
# converte para "aaaa-mm-dd", que pode ser comparada em ordem de data.
_DATA_ISO_PEDIDO = (
    "substr(p.data_pedido, 7, 4) || '-' || "
    "substr(p.data_pedido, 4, 2) || '-' || "
    "substr(p.data_pedido, 1, 2)"
)


def listar_pedido(
    data_inicio=None,
    data_fim=None,
    status=None,
    busca=None
):
    """
    Lista pedidos com filtros opcionais.

    data_inicio / data_fim: texto "aaaa-mm-dd" (inclusivos).
    status: nome exato do status (ex.: "Pago").
    busca: número do pedido, nome/CPF do cliente ou nome de produto.
    """
    condicoes = []
    parametros = []

    if data_inicio:
        condicoes.append(f"{_DATA_ISO_PEDIDO} >= ?")
        parametros.append(data_inicio)

    if data_fim:
        condicoes.append(f"{_DATA_ISO_PEDIDO} <= ?")
        parametros.append(data_fim)

    if status:
        condicoes.append("p.status = ?")
        parametros.append(status)

    if busca:
        termo = f"%{busca}%"
        condicoes.append("""(
            CAST(p.id_pedido AS TEXT) = ?
            OR c.nome_cliente LIKE ?
            OR c.cpf LIKE ?
            OR EXISTS (
                SELECT 1
                FROM itens_pedidos i
                JOIN produtos pr ON pr.id_produto = i.produto_id
                WHERE i.pedido_id = p.id_pedido
                  AND pr.nome_produto LIKE ?
            )
        )""")
        parametros.extend([busca.lstrip("#"), termo, termo, termo])

    where = ("WHERE " + " AND ".join(condicoes)) if condicoes else ""

    with conexao_segura() as banco:
        pedidos = banco.execute(f"""
            SELECT p.*,
                   c.cpf AS cpf_cliente,
                   c.nome_cliente AS nome_cliente
            FROM pedido p
            LEFT JOIN clientes c
                ON c.id_cliente = p.cliente_id
            {where}
            ORDER BY p.id_pedido DESC
        """, parametros).fetchall()

    return pedidos


def _colunas_de(banco, tabela):
    return {
        linha["name"]
        for linha in banco.execute(f"PRAGMA table_info({tabela})")
    }


def resumo_itens_pedidos(ids_pedidos):
    """
    Devolve {id_pedido: [ {"nome", "quantidade", "tipo"} ... ]}.
    Itens vindos de um combo são agrupados em uma única linha
    com tipo "Combo".
    """
    ids_pedidos = list(ids_pedidos)
    resumo = {id_pedido: [] for id_pedido in ids_pedidos}

    if not ids_pedidos:
        return resumo

    with conexao_segura() as banco:
        tem_combo = "combo_nome" in _colunas_de(banco, "itens_pedidos")
        coluna_combo = "i.combo_nome" if tem_combo else "NULL"
        marcas = ", ".join("?" for _ in ids_pedidos)

        linhas = banco.execute(f"""
            SELECT i.pedido_id,
                   i.quantidade,
                   pr.nome_produto,
                   {coluna_combo} AS combo_nome
            FROM itens_pedidos i
            LEFT JOIN produtos pr ON pr.id_produto = i.produto_id
            WHERE i.pedido_id IN ({marcas})
            ORDER BY i.id_item
        """, ids_pedidos).fetchall()

    combos_vistos = set()

    for linha in linhas:
        lista = resumo[linha["pedido_id"]]

        if linha["combo_nome"]:
            chave = (linha["pedido_id"], linha["combo_nome"])
            if chave in combos_vistos:
                continue
            combos_vistos.add(chave)
            lista.append({
                "nome": linha["combo_nome"],
                "quantidade": None,
                "tipo": "Combo",
            })
        else:
            lista.append({
                "nome": linha["nome_produto"] or "Produto removido",
                "quantidade": linha["quantidade"],
                "tipo": "Produto",
            })

    return resumo


def adicionar_pedido(
    cliente_id,
    data_pedido,
    status,
    valor_total
):
    with conexao_segura() as banco:
        cursor = banco.execute("""
            INSERT INTO pedido (
                cliente_id,
                data_pedido,
                status,
                valor_total
            )
            VALUES (?, ?, ?, ?)
        """, (
            cliente_id,
            data_pedido,
            status,
            valor_total
        ))

        return cursor.lastrowid


def atualizar_pedido(
    cliente_id,
    data_pedido,
    status,
    valor_total,
    id_pedido
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE pedido
            SET cliente_id = ?,
                data_pedido = ?,
                status = ?,
                valor_total = ?
            WHERE id_pedido = ?
        """, (
            cliente_id,
            data_pedido,
            status,
            valor_total,
            id_pedido
        ))


def buscar_pedido(id_pedido):
    with conexao_segura() as banco:
        pedido = banco.execute("""
            SELECT p.*, c.cpf AS cpf_cliente
            FROM pedido p
            LEFT JOIN clientes c
                ON c.id_cliente = p.cliente_id
            WHERE p.id_pedido = ?
        """, (id_pedido,)).fetchone()

    return pedido


def atualizar_pedido_status(id_pedido, novo_status):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE pedido
            SET status = ?
            WHERE id_pedido = ?
        """, (novo_status, id_pedido))


def excluir_pedido(id_pedido):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,))


# ==================================================
# ITENS DOS PEDIDOS
# ==================================================

def listar_itens_pedidos(id_pedido):
    with conexao_segura() as banco:
        itens = banco.execute("""
            SELECT i.*,
                   pr.nome_produto AS nome_produto
            FROM itens_pedidos i
            LEFT JOIN produtos pr
                ON pr.id_produto = i.produto_id
            WHERE i.pedido_id = ?
            ORDER BY i.id_item DESC
        """, (id_pedido,)).fetchall()

    return itens


def adicionar_item_pedido(
    pedido_id,
    produto_id,
    quantidade,
    preco_unitario,
    desconto
):
    with conexao_segura() as banco:
        banco.execute("""
            INSERT INTO itens_pedidos (
                pedido_id,
                produto_id,
                quantidade,
                preco_unitario,
                desconto
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            pedido_id,
            produto_id,
            quantidade,
            preco_unitario,
            desconto
        ))


def atualizar_item_pedido(
    id_item,
    pedido_id,
    produto_id,
    quantidade,
    preco_unitario,
    desconto
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE itens_pedidos
            SET pedido_id = ?,
                produto_id = ?,
                quantidade = ?,
                preco_unitario = ?,
                desconto = ?
            WHERE id_item = ?
        """, (
            pedido_id,
            produto_id,
            quantidade,
            preco_unitario,
            desconto,
            id_item
        ))


def buscar_item_pedido(id_item):
    with conexao_segura() as banco:
        item = banco.execute("""
            SELECT *
            FROM itens_pedidos
            WHERE id_item = ?
        """, (id_item,)).fetchone()

    return item


def excluir_item_pedido(id_item):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM itens_pedidos
            WHERE id_item = ?
        """, (id_item,))


# ==================================================
# COMBOS
# ==================================================

def _buscar_itens_combo(banco, id_combo):
    itens = banco.execute("""
        SELECT
            p.id_produto,
            p.nome_produto,
            p.descricao,
            p.preco,
            p.estoque,
            p.imagem,
            p.ativo,
            ci.quantidade AS qtd_no_combo
        FROM combo_itens ci
        JOIN produtos p
            ON p.id_produto = ci.produto_id
        WHERE ci.combo_id = ?
        ORDER BY p.nome_produto
    """, (id_combo,)).fetchall()

    return [dict(item) for item in itens]


def _completar_dados_combo(banco, registro):
    combo = dict(registro)

    itens = _buscar_itens_combo(
        banco,
        combo["id_combo"]
    )

    combo["itens"] = itens

    combo["quantidades"] = {
        item["id_produto"]: item["qtd_no_combo"]
        for item in itens
    }

    combo["valor_separado"] = sum(
        float(item["preco"]) * item["qtd_no_combo"]
        for item in itens
    )

    combo["economia"] = (
        combo["valor_separado"] - float(combo["preco"])
    )

    combo["disponivel"] = bool(
        itens and all(
            item["ativo"] == 1
            and item["estoque"] >= item["qtd_no_combo"]
            for item in itens
        )
    )

    # Quantos combos completos ainda podem ser vendidos.
    combo["max_unidades"] = (
        min(
            item["estoque"] // item["qtd_no_combo"]
            for item in itens
        )
        if combo["disponivel"]
        else 0
    )

    return combo


def listar_combos(apenas_ativos=True):
    with conexao_segura() as banco:
        if apenas_ativos:
            registros = banco.execute("""
                SELECT *
                FROM combos
                WHERE ativo = 1
                ORDER BY id_combo DESC
            """).fetchall()
        else:
            registros = banco.execute("""
                SELECT *
                FROM combos
                ORDER BY id_combo DESC
            """).fetchall()

        combos = [
            _completar_dados_combo(banco, registro)
            for registro in registros
        ]

    return combos


def buscar_combo(id_combo):
    with conexao_segura() as banco:
        registro = banco.execute("""
            SELECT *
            FROM combos
            WHERE id_combo = ?
        """, (id_combo,)).fetchone()

        if registro is None:
            return None

        combo = _completar_dados_combo(
            banco,
            registro
        )

    return combo


def _salvar_itens_combo(banco, id_combo, itens):
    """
    Recebe um dicionário no formato:
    {id_produto: quantidade}
    e salva os itens associados ao combo.
    """
    banco.execute("""
        DELETE FROM combo_itens
        WHERE combo_id = ?
    """, (id_combo,))

    for id_produto, quantidade in itens.items():
        id_produto = int(id_produto)
        quantidade = int(quantidade)

        if quantidade <= 0:
            continue

        produto = banco.execute("""
            SELECT id_produto
            FROM produtos
            WHERE id_produto = ?
        """, (id_produto,)).fetchone()

        if produto is None:
            raise ValueError(
                f"O produto {id_produto} não foi encontrado."
            )

        banco.execute("""
            INSERT INTO combo_itens (
                combo_id,
                produto_id,
                quantidade
            )
            VALUES (?, ?, ?)
        """, (
            id_combo,
            id_produto,
            quantidade
        ))


def adicionar_combo(
    nome,
    descricao,
    preco,
    imagem,
    itens=None
):
    with conexao_segura() as banco:
        cursor = banco.execute("""
            INSERT INTO combos (
                nome,
                descricao,
                preco,
                imagem,
                ativo
            )
            VALUES (?, ?, ?, ?, 1)
        """, (
            nome,
            descricao,
            preco,
            imagem
        ))

        id_combo = cursor.lastrowid

        _salvar_itens_combo(
            banco,
            id_combo,
            itens or {}
        )

        return id_combo


def atualizar_combo(
    id_combo,
    nome,
    descricao,
    preco,
    imagem,
    itens=None
):
    with conexao_segura() as banco:
        banco.execute("""
            UPDATE combos
            SET nome = ?,
                descricao = ?,
                preco = ?,
                imagem = ?
            WHERE id_combo = ?
        """, (
            nome,
            descricao,
            preco,
            imagem,
            id_combo
        ))

        if itens is not None:
            _salvar_itens_combo(
                banco,
                id_combo,
                itens
            )


def atualizar_status_combo(id_combo, novo_status):
    if novo_status not in (0, 1):
        raise ValueError("Status do combo inválido.")

    with conexao_segura() as banco:
        banco.execute("""
            UPDATE combos
            SET ativo = ?
            WHERE id_combo = ?
        """, (novo_status, id_combo))


def excluir_combo(id_combo):
    with conexao_segura() as banco:
        banco.execute("""
            DELETE FROM combos
            WHERE id_combo = ?
        """, (id_combo,))


# ==================================================
# CONFIGURAÇÕES DA LOJA
# Logo, proporção, nome e banner
# ==================================================

CONFIG_PADRAO = {
    "nome_loja": "Minha Loja",
    "cor_tema": "#2738F5",
    "cor_fundo": "#F4F5F8",
    "fonte_h1": "familjen",
    "frete_fixo": "0.00",
    "frete_endereco_origem": "",
    "frete_origem_lat": "",
    "frete_origem_lon": "",
    "frete_faixas": "[]",
    "logo": "",
    "logo_proporcao": "quadrado",
    "mostrar_nome": "1",
    "banner_imagem": "",
    "banner_proporcao": "quadrado",
    "banner_tamanho": "120",
    "banner_titulo": "Tudo o que você precisa, num só pedido.",
    "banner_texto": (
        "Descubra nossos produtos e aproveite "
        "ofertas especiais para você."
    ),
    "pix_chave": "",
    "pix_nome": "",
    "pix_cidade": "",
    "pix_whatsapp": "",
}


def cor_hex_valida(valor):
    """Aceita somente cores hexadecimais no formato #RRGGBB."""
    valor = str(valor or "")
    return (
        len(valor) == 7
        and valor.startswith("#")
        and all(caractere in "0123456789abcdefABCDEF" for caractere in valor[1:])
    )


FONTES_H1 = {"familjen", "arial", "georgia", "verdana", "courier"}

TAMANHO_IMAGEM_MIN = 40
TAMANHO_IMAGEM_MAX = 400

PROPORCOES_LOGO = {
    "quadrado",
    "horizontal",
    "vertical",
    "panoramico",
}


def obter_config():
    """
    Retorna as configurações salvas no banco.
    Configurações ainda não cadastradas usam os valores padrão.
    """
    with conexao_segura() as banco:
        linhas = banco.execute("""
            SELECT chave, valor
            FROM configuracao
        """).fetchall()

    config = CONFIG_PADRAO.copy()

    for linha in linhas:
        config[linha["chave"]] = linha["valor"] or ""

    if not cor_hex_valida(config.get("cor_tema")):
        config["cor_tema"] = CONFIG_PADRAO["cor_tema"]

    if config.get("fonte_h1") not in FONTES_H1:
        config["fonte_h1"] = CONFIG_PADRAO["fonte_h1"]

    if config.get("logo_proporcao") not in PROPORCOES_LOGO:
        config["logo_proporcao"] = "quadrado"

    if config.get("banner_proporcao") not in PROPORCOES_LOGO:
        config["banner_proporcao"] = "quadrado"

    try:
        tamanho = int(config.get("banner_tamanho"))
    except (TypeError, ValueError):
        tamanho = int(CONFIG_PADRAO["banner_tamanho"])

    config["banner_tamanho"] = str(
        min(TAMANHO_IMAGEM_MAX, max(TAMANHO_IMAGEM_MIN, tamanho))
    )

    if config.get("mostrar_nome") not in ("0", "1"):
        config["mostrar_nome"] = "1"

    return config


def salvar_config(valores):
    """
    Salva configurações novas ou atualiza as existentes.
    Recebe um dicionário com pares chave/valor.
    """
    valores_permitidos = set(CONFIG_PADRAO.keys())

    with conexao_segura() as banco:
        for chave, valor in valores.items():
            if chave not in valores_permitidos:
                continue

            if chave == "logo_proporcao":
                if valor not in PROPORCOES_LOGO:
                    raise ValueError(
                        "Proporção do logo inválida."
                    )

            if chave == "banner_proporcao":
                if valor not in PROPORCOES_LOGO:
                    raise ValueError(
                        "Proporção da imagem inválida."
                    )

            if chave == "banner_tamanho":
                try:
                    valor = int(valor)
                except (TypeError, ValueError):
                    raise ValueError(
                        "Tamanho da imagem inválido."
                    )

                if not (
                    TAMANHO_IMAGEM_MIN
                    <= valor
                    <= TAMANHO_IMAGEM_MAX
                ):
                    raise ValueError(
                        "Tamanho fora do limite permitido."
                    )

            if chave == "mostrar_nome":
                valor = str(valor)

                if valor not in ("0", "1"):
                    raise ValueError(
                        "Valor inválido para mostrar_nome."
                    )

            if chave in ("cor_tema", "cor_fundo") and not cor_hex_valida(valor):
                raise ValueError("Selecione uma cor válida para a loja.")

            if chave == "fonte_h1" and valor not in FONTES_H1:
                raise ValueError("Selecione uma fonte válida para os títulos.")

            if valor is not None:
                valor = str(valor)

            banco.execute("""
                INSERT INTO configuracao (chave, valor)
                VALUES (?, ?)
                ON CONFLICT(chave)
                DO UPDATE SET valor = excluded.valor
            """, (chave, valor))


# ==================================================
# AUTENTICAÇÃO
# ==================================================

def buscar_cliente_por_cpf(cpf):
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT *
            FROM clientes
            WHERE cpf = ?
        """, (cpf,)).fetchone()


def buscar_cliente_por_email(email):
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT
                cc.id_conta,
                cc.email,
                cc.senha_hash,
                c.id_cliente,
                c.nome_cliente
            FROM contas_clientes cc
            JOIN clientes c
                ON c.id_cliente = cc.cliente_id
            WHERE cc.email = ?
        """, (email.strip().lower(),)).fetchone()


def cadastrar_conta_cliente(cliente_id, email, senha_hash):
    with conexao_segura() as banco:
        cursor = banco.execute("""
            INSERT INTO contas_clientes (
                cliente_id,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (
            cliente_id,
            email.strip().lower(),
            senha_hash
        ))

        return cursor.lastrowid


def buscar_administrador_por_email(email):
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT *
            FROM administradores
            WHERE email = ?
        """, (email.strip().lower(),)).fetchone()

def buscar_administrador_por_id(id_admin):
    with conexao_segura() as banco:
        return banco.execute("""
            SELECT *
            FROM administradores
            WHERE id_admin = ?
        """, (id_admin,)).fetchone()


def atualizar_email_administrador(id_admin, novo_email):
    """Troca o e-mail do administrador. Levanta ValueError se já existir."""
    novo_email = novo_email.strip().lower()

    with conexao_segura() as banco:
        repetido = banco.execute("""
            SELECT id_admin
            FROM administradores
            WHERE email = ? AND id_admin <> ?
        """, (novo_email, id_admin)).fetchone()

        if repetido:
            raise ValueError("Este e-mail já está em uso.")

        cursor = banco.execute("""
            UPDATE administradores
            SET email = ?
            WHERE id_admin = ?
        """, (novo_email, id_admin))

        return cursor.rowcount == 1


def atualizar_senha_administrador(id_admin, nova_senha_hash):
    with conexao_segura() as banco:
        cursor = banco.execute("""
            UPDATE administradores
            SET senha_hash = ?
            WHERE id_admin = ?
        """, (nova_senha_hash, id_admin))

        return cursor.rowcount == 1

def criar_administrador_inicial(nome, email, senha_hash):
    with conexao_segura() as banco:
        existe = banco.execute("""
            SELECT id_admin
            FROM administradores
            LIMIT 1
        """).fetchone()

        if existe:
            return False

        banco.execute("""
            INSERT INTO administradores (
                nome,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (
            nome.strip(),
            email.strip().lower(),
            senha_hash
        ))

        return True


# ==================================================
# RECUPERAÇÃO E REDEFINIÇÃO DE SENHA
# ==================================================

from datetime import datetime, timedelta, timezone


def registrar_token_redefinicao(
    tipo_conta,
    id_conta,
    token_hash,
    validade_minutos=30
):
    """
    Registra somente o hash do token.
    O token original deve ser enviado ao usuário
    por um canal seguro, como e-mail.
    """
    if tipo_conta not in ("cliente", "admin"):
        raise ValueError("Tipo de conta inválido.")

    agora = datetime.now(timezone.utc)
    criado_em = agora.isoformat()
    expira_em = (
        agora + timedelta(minutes=validade_minutos)
    ).isoformat()

    with conexao_segura() as banco:
        banco.execute("""
            UPDATE tokens_redefinicao_senha
            SET usado_em = ?
            WHERE tipo_conta = ?
              AND id_conta = ?
              AND usado_em IS NULL
        """, (criado_em, tipo_conta, id_conta))

        banco.execute("""
            INSERT INTO tokens_redefinicao_senha (
                tipo_conta,
                id_conta,
                token_hash,
                criado_em,
                expira_em
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            tipo_conta,
            id_conta,
            token_hash,
            criado_em,
            expira_em
        ))


def redefinir_senha_com_token(
    token_hash,
    nova_senha_hash
):
    """
    Atualiza a senha somente se o token existir,
    estiver dentro do prazo e não tiver sido utilizado.
    O token é consumido na mesma transação.
    """
    agora = datetime.now(timezone.utc).isoformat()

    with conexao_segura() as banco:
        token = banco.execute("""
            SELECT
                id_token,
                tipo_conta,
                id_conta,
                expira_em
            FROM tokens_redefinicao_senha
            WHERE token_hash = ?
              AND usado_em IS NULL
        """, (token_hash,)).fetchone()

        if token is None:
            return False

        if token["expira_em"] <= agora:
            banco.execute("""
                UPDATE tokens_redefinicao_senha
                SET usado_em = ?
                WHERE id_token = ?
            """, (agora, token["id_token"]))

            return False

        if token["tipo_conta"] == "cliente":
            cursor = banco.execute("""
                UPDATE contas_clientes
                SET senha_hash = ?
                WHERE id_conta = ?
            """, (
                nova_senha_hash,
                token["id_conta"]
            ))

        elif token["tipo_conta"] == "admin":
            cursor = banco.execute("""
                UPDATE administradores
                SET senha_hash = ?
                WHERE id_admin = ?
            """, (
                nova_senha_hash,
                token["id_conta"]
            ))

        else:
            return False

        if cursor.rowcount != 1:
            return False

        banco.execute("""
            UPDATE tokens_redefinicao_senha
            SET usado_em = ?
            WHERE id_token = ?
              AND usado_em IS NULL
        """, (agora, token["id_token"]))

        return True


# ==================================================
# INICIALIZAÇÃO DIRETA DO BANCO
# ==================================================

if __name__ == "__main__":
    criar_banco()
    print("Banco de dados criado ou atualizado com sucesso.")