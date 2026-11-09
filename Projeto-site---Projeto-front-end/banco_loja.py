import os
import sqlite3
import math

from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo


# ============================================================
# CONFIGURAÇÃO DO BANCO DE DADOS
# ============================================================

DB_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "loja.db"
)

T_PRODUTOS = "produtos"
T_CLIENTES = "clientes"
T_PEDIDOS = "pedido"
T_ITENS = "itens_pedidos"
T_CONTAS_CLIENTES = "contas_clientes"


# ============================================================
# CONEXÃO E AUXILIARES
# ============================================================

def _conectar():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _colunas_tabela(conn, tabela):
    """Retorna os nomes das colunas de uma tabela."""

    resultado = conn.execute(
        f"PRAGMA table_info({tabela})"
    ).fetchall()

    return {linha["name"] for linha in resultado}


def _validar_dados_cliente(dados):
    """Valida os dados pessoais e o endereço completo de entrega."""
    campos = (
        "nome_cliente",
        "telefone",
        "cpf",
        "cep",
        "endereco",
    )
    for campo in campos:
        valor = dados.get(campo)
        if valor is None or not str(valor).strip():
            nome_campo = campo.replace("_", " ")
            raise ValueError(f"O campo {nome_campo} é obrigatório.")


def _normalizar_itens(itens):
    """Valida itens mantendo variações e personalizações distintas."""
    if not itens:
        return []
    agrupados = {}
    for item in itens:
        if not isinstance(item, (tuple, list)) or len(item) not in (2, 4):
            raise ValueError("Um item do carrinho é inválido.")
        try:
            produto_id = int(item[0]); quantidade = int(item[1])
            adicional = round(float(item[2]), 2) if len(item) == 4 else 0.0
        except (TypeError, ValueError):
            raise ValueError("Produto, quantidade ou adicional inválido.")
        personalizacao = str(item[3]) if len(item) == 4 else "[]"
        if produto_id <= 0 or quantidade <= 0 or adicional < 0:
            raise ValueError("Produto, quantidade ou adicional inválido.")
        chave = (produto_id, adicional, personalizacao)
        agrupados[chave] = agrupados.get(chave, 0) + quantidade
    return [(pid, qtd, extra, custom) for (pid, extra, custom), qtd in agrupados.items()]


# ============================================================
# MIGRAÇÃO: ORIGEM DO ITEM (PRODUTO OU COMBO)
# ============================================================

def garantir_colunas_item_combo():
    """
    Adiciona combo_id e combo_nome em itens_pedidos, sem apagar dados.
    Itens antigos ficam com NULL e são mostrados como "Produto".
    """
    conn = _conectar()

    try:
        colunas = _colunas_tabela(conn, T_ITENS)

        if not colunas:
            return

        if "combo_id" not in colunas:
            conn.execute(
                "ALTER TABLE itens_pedidos ADD COLUMN combo_id INTEGER"
            )

        if "combo_nome" not in colunas:
            conn.execute(
                "ALTER TABLE itens_pedidos ADD COLUMN combo_nome TEXT"
            )
        if "personalizacao" not in colunas:
            conn.execute(
                "ALTER TABLE itens_pedidos ADD COLUMN personalizacao TEXT"
            )

        conn.commit()

    finally:
        conn.close()


# ============================================================
# MIGRAÇÃO DOS CAMPOS DE PAGAMENTO
# ============================================================

def garantir_colunas_pagamento():
    """
    Adiciona os campos PIX à tabela pedido sem apagar pedidos antigos.
    Execute depois de criar as tabelas principais do banco.
    """

    conn = _conectar()

    try:
        colunas = _colunas_tabela(conn, T_PEDIDOS)

        if not colunas:
            raise RuntimeError(
                "A tabela 'pedido' não existe. "
                "Inicialize o banco antes da migração."
            )

        novas_colunas = {
            "status_pagamento": """
                ALTER TABLE pedido
                ADD COLUMN status_pagamento TEXT
                NOT NULL DEFAULT 'aguardando_pagamento'
            """,
            "forma_pagamento": """
                ALTER TABLE pedido
                ADD COLUMN forma_pagamento TEXT
                 NOT NULL DEFAULT 'pix'
            """,
            "pix_txid": """
                ALTER TABLE pedido
                ADD COLUMN pix_txid TEXT
            """,
            "pix_copia_cola": """
                ALTER TABLE pedido
                ADD COLUMN pix_copia_cola TEXT
            """,
            "pagamento_confirmado_em": """
                ALTER TABLE pedido
                ADD COLUMN pagamento_confirmado_em TEXT
            """,
            "pagamento_expira_em": """
                ALTER TABLE pedido
                ADD COLUMN pagamento_expira_em TEXT
            """,
            "valor_frete": """
                ALTER TABLE pedido
                ADD COLUMN valor_frete REAL NOT NULL DEFAULT 0
            """,
            "nome_entrega": "ALTER TABLE pedido ADD COLUMN nome_entrega TEXT",
            "telefone_entrega": "ALTER TABLE pedido ADD COLUMN telefone_entrega TEXT",
            "endereco_entrega": "ALTER TABLE pedido ADD COLUMN endereco_entrega TEXT",
            "cep_entrega": "ALTER TABLE pedido ADD COLUMN cep_entrega TEXT",
            "email_entrega": "ALTER TABLE pedido ADD COLUMN email_entrega TEXT",
                        "comprovante_pagamento": """
                ALTER TABLE pedido
                ADD COLUMN comprovante_pagamento TEXT
            """,

            "comprovante_enviado_em": """
                ALTER TABLE pedido
                ADD COLUMN comprovante_enviado_em TEXT
            """,
        }

        for nome_coluna, sql in novas_colunas.items():
            if nome_coluna not in colunas:
                conn.execute(sql)

        conn.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS idx_pedido_pix_txid
            ON pedido(pix_txid)
            WHERE pix_txid IS NOT NULL AND pix_txid <> ''
        """)

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# FINALIZAR COMPRA
# ============================================================

def finalizar_compra(dados, itens, combos=None, valor_frete=0.0):
    """
    Cria o pedido, atualiza os dados do cliente, registra os itens
    e desconta o estoque dentro de uma única transação.

    Quando o frete estiver desativado, o valor será sempre zero.
    """

    if not isinstance(dados, dict):
        raise ValueError("Os dados do cliente são inválidos.")

    import banco

    # Verifica a configuração de frete da loja.
    config = banco.obter_config()

    frete_ativo = (
        str(config.get("frete_ativo", "0")) == "1"
    )

    # Normaliza o valor do frete.
    try:
        valor_frete = round(
            max(float(valor_frete or 0), 0.0),
            2
        )
    except (TypeError, ValueError):
        valor_frete = 0.0

    # Frete desativado: nunca cobrar.
    if not frete_ativo:
        valor_frete = 0.0

    # CEP e endereço são obrigatórios mesmo com frete grátis.
    _validar_dados_cliente(dados)

    itens_normalizados = _normalizar_itens(itens)
    combos = combos or []

    if not itens_normalizados and not combos:
        raise ValueError("O carrinho está vazio.")

    garantir_colunas_item_combo()
    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        colunas_produtos = _colunas_tabela(conn, T_PRODUTOS)
        colunas_clientes = _colunas_tabela(conn, T_CLIENTES)
        colunas_pedidos = _colunas_tabela(conn, T_PEDIDOS)
        colunas_itens = _colunas_tabela(conn, T_ITENS)

        # ----------------------------------------------------
        # CONSULTAR PROMOÇÃO GERAL UMA ÚNICA VEZ
        # ----------------------------------------------------

        promo_geral = None
        produtos_excluidos = set()
        categorias_excluidas = set()
        promocao_geral_valida = False

        try:
            promo_geral = conn.execute("""
                SELECT percentual, inicio, fim, ativo
                FROM promocao_geral
                WHERE id = 1
            """).fetchone()

            excluidos = conn.execute("""
                SELECT produto_id
                FROM produtos_excluidos_promocao
            """).fetchall()

            produtos_excluidos = {
                int(row["produto_id"])
                for row in excluidos
            }

            # Categorias excluídas da promoção geral.
            categorias = conn.execute("""
                SELECT categoria_id
                FROM categorias_excluidas_promocao
            """).fetchall()

            categorias_excluidas = {
                int(row["categoria_id"])
                for row in categorias
            }

        except sqlite3.OperationalError:
            promo_geral = None
            produtos_excluidos = set()
            categorias_excluidas = set()
        if promo_geral and promo_geral["ativo"] == 1:
            try:
                percentual_geral = float(
                    promo_geral["percentual"]
                )

                agora = datetime.now(
                    ZoneInfo("America/Sao_Paulo")
                ).replace(tzinfo=None)

                def converter_data_promocao(
                    valor,
                    data_final=False
                ):
                    if not valor:
                        return None

                    valor = str(valor).strip()

                    if len(valor) == 10:
                        horario = (
                            "T23:59:59"
                            if data_final
                            else "T00:00:00"
                        )
                        valor += horario

                    data_convertida = datetime.fromisoformat(valor)

                    if data_convertida.tzinfo is not None:
                        data_convertida = (
                            data_convertida
                            .astimezone(
                                ZoneInfo("America/Sao_Paulo")
                            )
                            .replace(tzinfo=None)
                        )

                    return data_convertida

                inicio_promo = converter_data_promocao(
                    promo_geral["inicio"]
                )

                fim_promo = converter_data_promocao(
                    promo_geral["fim"],
                    data_final=True
                )

                promocao_geral_valida = (
                    math.isfinite(percentual_geral)
                    and 0 < percentual_geral < 100
                    and (
                        inicio_promo is None
                        or agora >= inicio_promo
                    )
                    and (
                        fim_promo is None
                        or agora <= fim_promo
                    )
                )

            except (
                TypeError,
                ValueError,
                OverflowError
            ):
                promocao_geral_valida = False

        # ----------------------------------------------------
        # VALIDAR ESTRUTURA DAS TABELAS
        # ----------------------------------------------------

        obrigatorias_produtos = {
            "id_produto",
            "nome_produto",
            "preco",
            "estoque",
        }

        if not obrigatorias_produtos.issubset(colunas_produtos):
            raise RuntimeError(
                "A tabela produtos não possui todas as colunas necessárias."
            )

        obrigatorias_clientes = {
            "id_cliente",
            "nome_cliente",
            "cpf",
            "telefone",
            "cep",
            "endereco",
        }

        if not obrigatorias_clientes.issubset(colunas_clientes):
            raise RuntimeError(
                "A tabela clientes não possui todas as colunas necessárias."
            )

        obrigatorias_pedidos = {
            "id_pedido",
            "cliente_id",
            "data_pedido",
            "status",
            "valor_total",
        }

        if not obrigatorias_pedidos.issubset(colunas_pedidos):
            raise RuntimeError(
                "A tabela pedido não possui todas as colunas necessárias."
            )

        obrigatorias_itens = {
            "pedido_id",
            "produto_id",
            "quantidade",
            "preco_unitario",
        }

        if not obrigatorias_itens.issubset(colunas_itens):
            raise RuntimeError(
                "A tabela itens_pedidos não possui todas as colunas necessárias."
            )

        # ----------------------------------------------------
        # 1. LOCALIZAR OU CADASTRAR O CLIENTE
        # ----------------------------------------------------

        cpf = str(dados["cpf"]).strip()
        nome_cliente = str(dados["nome_cliente"]).strip()
        telefone = str(dados["telefone"]).strip()
        cep = str(dados.get("cep") or "").strip()
        endereco = str(dados.get("endereco") or "").strip()

        cliente = conn.execute("""
            SELECT id_cliente
            FROM clientes
            WHERE cpf = ?
        """, (cpf,)).fetchone()

        if cliente:
            id_cliente = cliente["id_cliente"]

            conn.execute("""
                UPDATE clientes
                SET nome_cliente = ?,
                    telefone = ?,
                    cep = ?,
                    endereco = ?
                WHERE id_cliente = ?
            """, (
                nome_cliente,
                telefone,
                cep,
                endereco,
                id_cliente,
            ))

        else:
            cursor_cliente = conn.execute("""
                INSERT INTO clientes (
                    nome_cliente,
                    telefone,
                    cpf,
                    cep,
                    endereco
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                nome_cliente,
                telefone,
                cpf,
                cep,
                endereco,
            ))

            id_cliente = cursor_cliente.lastrowid

        # ----------------------------------------------------
        # 2. VALIDAR PRODUTOS E PREÇOS
        # ----------------------------------------------------

        linhas_pedido = []
        total = 0.0
        reservado = {}

        for (
            id_produto,
            quantidade,
            adicional,
            personalizacao
        ) in itens_normalizados:

            produto = conn.execute("""
                SELECT *
                FROM produtos
                WHERE id_produto = ?
            """, (id_produto,)).fetchone()

            if produto is None:
                raise ValueError(
                    "Um dos produtos do carrinho não existe mais."
                )

            if (
                "ativo" in colunas_produtos
                and produto["ativo"] != 1
            ):
                raise ValueError(
                    f'O produto "{produto["nome_produto"]}" '
                    "está indisponível."
                )

            estoque = produto["estoque"]

            if estoque is None or quantidade > estoque:
                raise ValueError(
                    f'Estoque insuficiente para '
                    f'"{produto["nome_produto"]}". '
                    f"Disponível: {estoque or 0}."
                )

            # Calcula preço final do produto.
            preco_normal = float(produto["preco"])

            if (
                not math.isfinite(preco_normal)
                or preco_normal < 0
            ):
                raise ValueError(
                    f'O preço do produto "{produto["nome_produto"]}" '
                    "é inválido."
                )

            precos_validos = [preco_normal]

            # Promoção individual.
            if "preco_promocional" in colunas_produtos:
                preco_individual = produto["preco_promocional"]

                if preco_individual is not None:
                    try:
                        preco_individual = float(preco_individual)

                        if (
                            math.isfinite(preco_individual)
                            and 0 < preco_individual < preco_normal
                        ):
                            precos_validos.append(
                                preco_individual
                            )

                    except (TypeError, ValueError):
                        pass

            # Promoção geral.
            id_atual = int(produto["id_produto"])

            produto_ativo = (
                "ativo" in colunas_produtos
                and produto["ativo"] == 1
            )

            produto_excluido = (
                id_atual in produtos_excluidos
            )

            # Verifica a categoria do produto.
            categoria_id = produto["categoria_id"]

            categoria_excluida = (
                categoria_id is not None
                and int(categoria_id) in categorias_excluidas
            )

            if (
                promocao_geral_valida
                and produto_ativo
                and not produto_excluido
                and not categoria_excluida
            ):
                preco_geral = round(
                    preco_normal * (
                        1 - percentual_geral / 100
                    ),
                    2
                )

                if 0 < preco_geral < preco_normal:
                    precos_validos.append(preco_geral)

            preco = round(min(precos_validos), 2)

            # Adicionais das opções não recebem desconto.
            preco = round(preco + adicional, 2)

            subtotal = round(preco * quantidade, 2)
            total += subtotal

            reservado[id_produto] = (
                reservado.get(id_produto, 0) + quantidade
            )

            linhas_pedido.append({
                "id_produto": id_produto,
                "nome_produto": produto["nome_produto"],
                "quantidade": quantidade,
                "preco_unitario": preco,
                "subtotal": subtotal,
                "personalizacao": personalizacao,
            })

        # ----------------------------------------------------
        # 3. VALIDAR COMBOS E SEUS COMPONENTES
        # ----------------------------------------------------

        for item_combo in combos:

            if (
                not isinstance(item_combo, (tuple, list))
                or len(item_combo) != 2
            ):
                raise ValueError(
                    "Um combo do carrinho é inválido."
                )

            try:
                id_combo = int(item_combo[0])
                qtd_combo = int(item_combo[1])

            except (TypeError, ValueError):
                raise ValueError(
                    "Combo ou quantidade inválidos."
                )

            if id_combo <= 0 or qtd_combo <= 0:
                raise ValueError(
                    "O combo e sua quantidade precisam ser válidos."
                )

            combo = conn.execute("""
                SELECT *
                FROM combos
                WHERE id_combo = ?
            """, (id_combo,)).fetchone()

            if combo is None or combo["ativo"] != 1:
                raise ValueError(
                    "Um dos combos do carrinho está indisponível."
                )

            componentes = conn.execute("""
                SELECT
                    p.*,
                    ci.quantidade AS qtd_no_combo
                FROM combo_itens ci
                JOIN produtos p
                    ON p.id_produto = ci.produto_id
                WHERE ci.combo_id = ?
            """, (id_combo,)).fetchall()

            if not componentes:
                raise ValueError(
                    f'O combo "{combo["nome"]}" não possui produtos.'
                )

            valor_separado = sum(
                float(c["preco"]) * int(c["qtd_no_combo"])
                for c in componentes
            )

            preco_combo = float(combo["preco"])

            if (
                not math.isfinite(preco_combo)
                or preco_combo < 0
            ):
                raise ValueError(
                    "O preço de um combo é inválido."
                )

            subtotal_combo = round(
                preco_combo * qtd_combo,
                2
            )

            total = round(total + subtotal_combo, 2)

            fator = (
                preco_combo / valor_separado
                if valor_separado > 0
                else 0
            )

            for componente in componentes:

                if componente["ativo"] != 1:
                    raise ValueError(
                        f'O produto "{componente["nome_produto"]}" '
                        f'do combo "{combo["nome"]}" está indisponível.'
                    )

                necessario = (
                    int(componente["qtd_no_combo"]) * qtd_combo
                )

                id_componente = componente["id_produto"]

                reservado[id_componente] = (
                    reservado.get(id_componente, 0) + necessario
                )

                if reservado[id_componente] > (
                    componente["estoque"] or 0
                ):
                    raise ValueError(
                        f'Estoque insuficiente para o combo '
                        f'"{combo["nome"]}", produto '
                        f'"{componente["nome_produto"]}".'
                    )

                preco_item = round(
                    float(componente["preco"]) * fator,
                    2
                )

                linhas_pedido.append({
                    "id_produto": id_componente,
                    "nome_produto": componente["nome_produto"],
                    "quantidade": necessario,
                    "preco_unitario": preco_item,
                    "subtotal": round(
                        preco_item * necessario,
                        2
                    ),
                    "combo_id": id_combo,
                    "combo_nome": combo["nome"],
                })

        # ----------------------------------------------------
        # 4. SOMAR FRETE E VALIDAR ESTOQUE
        # ----------------------------------------------------

        # Proteção adicional: frete desativado nunca é cobrado.
        if not frete_ativo:
            valor_frete = 0.0

        total = round(total + valor_frete, 2)

        for id_produto, quantidade_total in reservado.items():

            produto = conn.execute("""
                SELECT nome_produto, estoque
                FROM produtos
                WHERE id_produto = ?
            """, (id_produto,)).fetchone()

            if (
                produto is None
                or produto["estoque"] is None
                or quantidade_total > produto["estoque"]
            ):
                nome = (
                    produto["nome_produto"]
                    if produto else str(id_produto)
                )

                disponivel = (
                    produto["estoque"] or 0
                    if produto else 0
                )

                raise ValueError(
                    f'Estoque insuficiente para "{nome}". '
                    f"Disponível: {disponivel}."
                )

        # ----------------------------------------------------
        # 5. CRIAR O PEDIDO
        # ----------------------------------------------------
        forma_pagamento = str(
            dados.get("forma_pagamento", "pix")
        ).strip().lower()

        if forma_pagamento not in ("pix", "whatsapp"):
            raise ValueError(
                "Forma de pagamento inválida."
            )

        colunas_pedido = [
            "cliente_id",
            "data_pedido",
            "status",
            "valor_total",
        ]

        valores_pedido = [
            id_cliente,
            datetime.now().strftime("%d/%m/%Y %H:%M"),
            "Pendente",
            total,
        ]

        if "forma_pagamento" in colunas_pedidos:
            colunas_pedido.append("forma_pagamento")
            valores_pedido.append(forma_pagamento)

        if "status_pagamento" in colunas_pedidos:
            colunas_pedido.append("status_pagamento")
            valores_pedido.append("aguardando_pagamento")

        if "valor_frete" in colunas_pedidos:
            colunas_pedido.append("valor_frete")
            valores_pedido.append(valor_frete)

        # Snapshot do endereço: alterações futuras no cadastro do cliente
        # não modificam os dados de entrega deste pedido já realizado.
        dados_entrega = {
            "nome_entrega": nome_cliente,
            "telefone_entrega": telefone,
            "endereco_entrega": endereco,
            "cep_entrega": cep,
            "email_entrega": str(dados.get("email") or "").strip().lower(),
        }
        for coluna, valor in dados_entrega.items():
            if coluna in colunas_pedidos:
                colunas_pedido.append(coluna)
                valores_pedido.append(valor)

        placeholders = ", ".join(
            "?" for _ in colunas_pedido
        )

        nomes_colunas = ", ".join(colunas_pedido)

        cursor_pedido = conn.execute(
            f"""
            INSERT INTO pedido ({nomes_colunas})
            VALUES ({placeholders})
            """,
            valores_pedido,
        )

        id_pedido = cursor_pedido.lastrowid

        # ----------------------------------------------------
        # 6. REGISTRAR OS ITENS DO PEDIDO
        # ----------------------------------------------------

        for item in linhas_pedido:

            colunas_item = [
                "pedido_id",
                "produto_id",
                "quantidade",
                "preco_unitario",
            ]

            valores_item = [
                id_pedido,
                item["id_produto"],
                item["quantidade"],
                item["preco_unitario"],
            ]

            if "desconto" in colunas_itens:
                colunas_item.append("desconto")
                valores_item.append(0)

            if "combo_id" in colunas_itens:
                colunas_item.append("combo_id")
                valores_item.append(item.get("combo_id"))

            if "combo_nome" in colunas_itens:
                colunas_item.append("combo_nome")
                valores_item.append(item.get("combo_nome"))

            if "personalizacao" in colunas_itens:
                colunas_item.append("personalizacao")
                valores_item.append(
                    item.get("personalizacao", "[]")
                )

            conn.execute(
                f"""
                INSERT INTO itens_pedidos (
                    {", ".join(colunas_item)}
                )
                VALUES (
                    {", ".join("?" for _ in colunas_item)}
                )
                """,
                valores_item,
            )

        # ----------------------------------------------------
        # 7. DESCONTAR ESTOQUE
        # ----------------------------------------------------

        for id_produto, quantidade_total in reservado.items():

            cursor_estoque = conn.execute("""
                UPDATE produtos
                SET estoque = estoque - ?
                WHERE id_produto = ?
                  AND estoque >= ?
            """, (
                quantidade_total,
                id_produto,
                quantidade_total,
            ))

            if cursor_estoque.rowcount != 1:
                raise ValueError(
                    "O estoque mudou durante a compra. "
                    "Atualize o carrinho e tente novamente."
                )

        conn.commit()
        return id_pedido

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

# ============================================================
# LISTAR PEDIDOS DE UM CLIENTE
# ============================================================

def listar_pedidos_por_cpf(cpf):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT p.*
            FROM pedido p
            JOIN clientes c
                ON c.id_cliente = p.cliente_id
            WHERE c.cpf = ?
            ORDER BY p.id_pedido DESC
        """, (str(cpf).strip(),)).fetchall()

    finally:
        conn.close()


# ============================================================
# BUSCAR PEDIDO PERTENCENTE AO CLIENTE
# ============================================================

def buscar_pedido_do_cliente(id_pedido, cpf):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT p.*
            FROM pedido p
            JOIN clientes c
                ON c.id_cliente = p.cliente_id
            WHERE p.id_pedido = ?
              AND c.cpf = ?
        """, (
            id_pedido,
            str(cpf).strip(),
        )).fetchone()

    finally:
        conn.close()


# ============================================================
# LISTAR ITENS DO PEDIDO
# ============================================================

def listar_itens_com_nome(id_pedido):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                i.*,
                pr.nome_produto
            FROM itens_pedidos i
            LEFT JOIN produtos pr
                ON pr.id_produto = i.produto_id
            WHERE i.pedido_id = ?
            ORDER BY i.rowid
        """, (id_pedido,)).fetchall()

    finally:
        conn.close()


# ============================================================
# TABELA DE CONTAS DE CLIENTES
# ============================================================

def criar_tabela_contas_clientes():
    conn = _conectar()

    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS contas_clientes (
                id_conta INTEGER PRIMARY KEY AUTOINCREMENT,
                cliente_id INTEGER NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (cliente_id)
                    REFERENCES clientes(id_cliente)
                    ON DELETE CASCADE
            )
        """)

        conn.commit()

    finally:
        conn.close()


# ============================================================
# BUSCAR CLIENTE POR CPF
# ============================================================

def buscar_cliente_por_cpf(cpf):
    conn = _conectar()

    try:
        return conn.execute("""
            SELECT *
            FROM clientes
            WHERE cpf = ?
        """, (str(cpf).strip(),)).fetchone()

    finally:
        conn.close()


# ============================================================
# BUSCAR CLIENTE POR E-MAIL
# ============================================================

def buscar_cliente_por_email(email):
    criar_tabela_contas_clientes()

    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                cc.id_conta,
                cc.email,
                cc.senha_hash,
                c.id_cliente,
                c.nome_cliente
            FROM contas_clientes cc
            JOIN clientes c
                ON c.id_cliente = cc.cliente_id
            WHERE cc.email = ? COLLATE NOCASE
        """, (str(email).strip().lower(),)).fetchone()

    finally:
        conn.close()


# ============================================================
# ADICIONAR CLIENTE
# ============================================================

def adicionar_cliente(
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco
):
    dados = {
        "nome_cliente": nome_cliente,
        "telefone": telefone,
        "cpf": cpf,
        "cep": cep,
        "endereco": endereco,
    }

    _validar_dados_cliente(dados)

    conn = _conectar()

    try:
        cursor = conn.execute("""
            INSERT INTO clientes (
                nome_cliente,
                telefone,
                cpf,
                cep,
                endereco
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            nome_cliente.strip(),
            telefone.strip(),
            cpf.strip(),
            cep.strip(),
            endereco.strip(),
        ))

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# CADASTRAR CONTA DE CLIENTE
# ============================================================

def cadastrar_conta_cliente(cliente_id, email, senha_hash):
    criar_tabela_contas_clientes()

    email = str(email).strip().lower()

    if not email or not senha_hash:
        raise ValueError("E-mail e senha são obrigatórios.")

    conn = _conectar()

    try:
        cursor = conn.execute("""
            INSERT INTO contas_clientes (
                cliente_id,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (cliente_id, email, senha_hash))

        conn.commit()
        return cursor.lastrowid

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# EXCEÇÃO PARA CADASTRO DUPLICADO
# ============================================================

class CadastroDuplicado(Exception):
    def __init__(self, campo):
        super().__init__(campo)
        self.campo = campo


# ============================================================
# CADASTRAR CLIENTE COM CONTA
# ============================================================

def cadastrar_cliente_com_conta(
    nome_cliente,
    telefone,
    cpf,
    cep,
    endereco,
    email,
    senha_hash
):
    dados = {
        "nome_cliente": nome_cliente,
        "telefone": telefone,
        "cpf": cpf,
        "cep": cep,
        "endereco": endereco,
    }

    _validar_dados_cliente(dados)

    email = str(email).strip().lower()

    if not email or not senha_hash:
        raise ValueError("E-mail e senha são obrigatórios.")

    criar_tabela_contas_clientes()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        conta_existente = conn.execute("""
            SELECT 1
            FROM contas_clientes
            WHERE email = ? COLLATE NOCASE
        """, (email,)).fetchone()

        if conta_existente:
            raise CadastroDuplicado("email")

        cliente = conn.execute("""
            SELECT id_cliente
            FROM clientes
            WHERE cpf = ?
        """, (cpf.strip(),)).fetchone()

        if cliente:
            id_cliente = cliente["id_cliente"]

            conta_cliente = conn.execute("""
                SELECT 1
                FROM contas_clientes
                WHERE cliente_id = ?
            """, (id_cliente,)).fetchone()

            if conta_cliente:
                raise CadastroDuplicado("cpf")

            conn.execute("""
                UPDATE clientes
                SET nome_cliente = ?,
                    telefone = ?,
                    cep = ?,
                    endereco = ?
                WHERE id_cliente = ?
            """, (
                nome_cliente.strip(),
                telefone.strip(),
                cep.strip(),
                endereco.strip(),
                id_cliente,
            ))

        else:
            cursor_cliente = conn.execute("""
                INSERT INTO clientes (
                    nome_cliente,
                    telefone,
                    cpf,
                    cep,
                    endereco
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                nome_cliente.strip(),
                telefone.strip(),
                cpf.strip(),
                cep.strip(),
                endereco.strip(),
            ))

            id_cliente = cursor_cliente.lastrowid

        conn.execute("""
            INSERT INTO contas_clientes (
                cliente_id,
                email,
                senha_hash
            )
            VALUES (?, ?, ?)
        """, (id_cliente, email, senha_hash))

        conn.commit()
        return id_cliente

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# REGISTRAR DADOS DO PIX
# ============================================================

def registrar_dados_pix(id_pedido, pix_copia_cola, txid=None):
    """
    Registra um código PIX válido fornecido pela instituição
    financeira ou por um provedor de pagamentos.

    Não cria nem valida um pagamento bancário por conta própria.
    """

    if (
        not pix_copia_cola
        or not str(pix_copia_cola).strip()
    ):
        raise ValueError("O código PIX é obrigatório.")

    pix_copia_cola = str(pix_copia_cola).strip()

    if txid is not None:
        txid = str(txid).strip() or None

    garantir_colunas_pagamento()

    agora = datetime.now()
    expiracao = agora + timedelta(minutes=30)

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT id_pedido, status_pagamento
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status_pagamento"] == "pago":
            raise ValueError("Este pedido já foi pago.")

        if pedido["status_pagamento"] == "expirado":
            raise ValueError(
                "Este pedido expirou. Gere um novo pedido."
            )

        conn.execute("""
            UPDATE pedido
            SET pix_copia_cola = ?,
                pix_txid = ?,
                status_pagamento = 'aguardando_pagamento',
                pagamento_expira_em = ?
            WHERE id_pedido = ?
        """, (
            pix_copia_cola,
            txid,
            expiracao.isoformat(timespec="seconds"),
            id_pedido,
        ))

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# BUSCAR PEDIDO PARA EXIBIR PAGAMENTO
# ============================================================

def buscar_pedido_pagamento(id_pedido):
    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                id_pedido,
                valor_total,
                status,
                status_pagamento,
                forma_pagamento,
                pix_txid,
                pix_copia_cola,
                pagamento_confirmado_em,
                pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

    finally:
        conn.close()


# ============================================================
# ATUALIZAR EXPIRAÇÃO DO PIX
# ============================================================

def atualizar_expiracao_pagamento(id_pedido):
    """Expira um pagamento pendente após o prazo configurado."""

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT status_pagamento, pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        expirou = False

        if (
            pedido["status_pagamento"] == "aguardando_pagamento"
            and pedido["pagamento_expira_em"]
        ):
            expiracao = datetime.fromisoformat(
                pedido["pagamento_expira_em"]
            )

            if datetime.now() >= expiracao:
                cursor = conn.execute("""
                    UPDATE pedido
                    SET status_pagamento = 'expirado'
                    WHERE id_pedido = ?
                      AND status_pagamento = 'aguardando_pagamento'
                """, (id_pedido,))

                expirou = cursor.rowcount == 1

        conn.commit()
        return expirou

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# CONFIRMAR PAGAMENTO MANUALMENTE
# ============================================================

def confirmar_pagamento_manual(id_pedido):
    """
    Marca o pagamento como pago.

    ATENÇÃO:
    Chame somente a partir de uma rota administrativa protegida
    e depois de verificar o recebimento real no extrato bancário.
    Esta função não consulta o banco nem verifica transferências.
    """

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT
                status_pagamento,
                pagamento_expira_em
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status_pagamento"] == "pago":
            conn.commit()
            return False

        if pedido["status_pagamento"] != "aguardando_pagamento":
            raise ValueError(
                "O pedido não está aguardando pagamento."
            )

        if pedido["pagamento_expira_em"]:
            expiracao = datetime.fromisoformat(
                pedido["pagamento_expira_em"]
            )

            if datetime.now() >= expiracao:
                conn.execute("""
                    UPDATE pedido
                    SET status_pagamento = 'expirado'
                    WHERE id_pedido = ?
                      AND status_pagamento = 'aguardando_pagamento'
                """, (id_pedido,))

                conn.commit()

                raise ValueError(
                    "O prazo do pagamento expirou."
                )

        agora = datetime.now().isoformat(timespec="seconds")

        cursor = conn.execute("""
            UPDATE pedido
            SET status_pagamento = 'pago',
                pagamento_confirmado_em = ?
            WHERE id_pedido = ?
              AND status_pagamento = 'aguardando_pagamento'
        """, (agora, id_pedido))

        if cursor.rowcount != 1:
            raise ValueError(
                "Não foi possível confirmar o pagamento."
            )

        conn.commit()
        return True

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# INICIALIZAÇÃO E CONTA DO CLIENTE
# ============================================================

def criar_banco():
    """
    As tabelas principais são criadas por banco.criar_banco().
    Aqui garantimos apenas a tabela de contas dos clientes.
    """
    criar_tabela_contas_clientes()


def buscar_conta_cliente_por_id(id_cliente):
    conn = _conectar()

    try:
        return conn.execute(
            f"""
            SELECT *
            FROM {T_CONTAS_CLIENTES}
            WHERE cliente_id = ?
            """,
            (id_cliente,),
        ).fetchone()

    finally:
        conn.close()


def atualizar_senha_cliente(id_cliente, senha_hash):
    conn = _conectar()

    try:
        cursor = conn.execute(
            f"""
            UPDATE {T_CONTAS_CLIENTES}
            SET senha_hash = ?
            WHERE cliente_id = ?
            """,
            (senha_hash, id_cliente),
        )
        conn.commit()
        return cursor.rowcount > 0

    finally:
        conn.close()


# ============================================================
# CONFIRMAÇÃO MANUAL DO PAGAMENTO PIX
# ============================================================

STATUS_AGUARDANDO = "Aguardando confirmação"


def informar_pagamento(id_pedido):
    """
    O cliente informa que realizou o pagamento.
    Só permite alterar pedidos com status Pendente.
    """

    conn = _conectar()

    try:
        cursor = conn.execute(
            """
            UPDATE pedido
            SET status = ?
            WHERE id_pedido = ?
              AND status = 'Pendente'
            """,
            (
                STATUS_AGUARDANDO,
                id_pedido
            )
        )

        conn.commit()

        return cursor.rowcount > 0

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

 # ============================================================
# COMPROVANTE DE PAGAMENTO PIX
# ============================================================

def registrar_comprovante_pagamento(id_pedido, nome_arquivo):
    """
    Registra ou substitui o comprovante enviado pelo cliente.
    O pedido passa para Aguardando confirmação.
    """

    if not nome_arquivo:
        raise ValueError("Arquivo do comprovante inválido.")

    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT id_pedido, status
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status"] == "Pago":
            raise ValueError("Este pedido já foi pago.")

        if pedido["status"] not in (
            "Pendente",
            STATUS_AGUARDANDO
        ):
            raise ValueError(
                "Este pedido não está aguardando pagamento."
            )

        agora = datetime.now(
            ZoneInfo("America/Sao_Paulo")
        ).isoformat(timespec="seconds")

        cursor = conn.execute("""
            UPDATE pedido
            SET comprovante_pagamento = ?,
                comprovante_enviado_em = ?,
                status = ?
            WHERE id_pedido = ?
              AND status IN (?, ?)
        """, (
            nome_arquivo,
            agora,
            STATUS_AGUARDANDO,
            id_pedido,
            "Pendente",
            STATUS_AGUARDANDO
        ))

        if cursor.rowcount != 1:
            raise ValueError(
                "Não foi possível registrar o comprovante."
            )

        conn.commit()
        return True

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


def buscar_comprovante_pagamento(id_pedido):
    """Busca os dados do comprovante de um pedido."""

    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        return conn.execute("""
            SELECT
                id_pedido,
                comprovante_pagamento,
                comprovante_enviado_em,
                status
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

    finally:
        conn.close()


def rejeitar_comprovante_pagamento(id_pedido):
    """
    Rejeita o comprovante e permite que o cliente envie outro.

    Retorna o nome do arquivo anterior para que a rota
    administrativa possa apagá-lo depois da atualização.
    """

    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT
                comprovante_pagamento,
                status
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status"] != STATUS_AGUARDANDO:
            raise ValueError(
                "Este pedido não está aguardando confirmação."
            )

        if not pedido["comprovante_pagamento"]:
            raise ValueError(
                "Este pedido não possui comprovante enviado."
            )

        arquivo_anterior = pedido["comprovante_pagamento"]

        conn.execute("""
            UPDATE pedido
            SET comprovante_pagamento = NULL,
                comprovante_enviado_em = NULL,
                status = 'Pendente'
            WHERE id_pedido = ?
              AND status = ?
        """, (
            id_pedido,
            STATUS_AGUARDANDO
        ))

        conn.commit()

        return arquivo_anterior

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()


# ============================================================
# CONFIRMAR PAGAMENTO COM COMPROVANTE
# ============================================================


def confirmar_pagamento_admin(
    id_pedido,
    permitir_sem_comprovante=False
):
    """
    Confirma o pagamento após a conferência do extrato bancário.

    No modo de envio pelo site, exige comprovante registrado.
    No modo WhatsApp, permite confirmação sem arquivo no site.
    """

    garantir_colunas_pagamento()

    conn = _conectar()

    try:
        conn.execute("BEGIN IMMEDIATE")

        pedido = conn.execute("""
            SELECT
                status,
                comprovante_pagamento
            FROM pedido
            WHERE id_pedido = ?
        """, (id_pedido,)).fetchone()

        if pedido is None:
            raise ValueError("Pedido não encontrado.")

        if pedido["status"] == "Pago":
            conn.commit()
            return False

        status_atual = pedido["status"]
        comprovante = pedido["comprovante_pagamento"]

        if permitir_sem_comprovante:

            if status_atual not in (
                "Pendente",
                STATUS_AGUARDANDO
            ):
                raise ValueError(
                    "O pedido não está aguardando pagamento."
                )

        else:

            if status_atual != STATUS_AGUARDANDO:
                raise ValueError(
                    "O pedido não está aguardando confirmação."
                )

            if not comprovante:
                raise ValueError(
                    "Não é possível confirmar sem um comprovante."
                )

        agora = datetime.now(
            ZoneInfo("America/Sao_Paulo")
        ).isoformat(timespec="seconds")

        cursor = conn.execute("""
            UPDATE pedido
            SET status = 'Pago',
                status_pagamento = 'pago',
                pagamento_confirmado_em = ?
            WHERE id_pedido = ?
              AND status = ?
        """, (
            agora,
            id_pedido,
            status_atual
        ))

        if cursor.rowcount != 1:
            raise ValueError(
                "Não foi possível confirmar o pagamento."
            )

        conn.commit()
        return True

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()
