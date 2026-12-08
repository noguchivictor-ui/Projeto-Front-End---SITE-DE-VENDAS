"""Extensões incrementais da loja existente. Usa o mesmo loja.db e sessão Flask."""
import os, sqlite3, uuid, math
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import (
    Blueprint, render_template, request, redirect,
    url_for, flash, session, current_app, jsonify, g
)
from werkzeug.utils import secure_filename
import json

bp = Blueprint('melhorias', __name__)

ALLOWED={'.jpg','.jpeg','.png','.webp'}
def db():
    c=sqlite3.connect(os.path.join(current_app.root_path,'loja.db')); c.row_factory=sqlite3.Row; c.execute('PRAGMA foreign_keys=ON'); return c

def admin():
    return session.get('admin_id') is not None

def require_admin():
    if not admin():
        flash('Faça login como administrador para acessar esta página.','erro')
        return redirect(url_for('login_admin'))
    return None

def init_db():
    c=db()
    c.executescript('''
    CREATE TABLE IF NOT EXISTS banners(id INTEGER PRIMARY KEY AUTOINCREMENT,titulo TEXT,imagem TEXT NOT NULL,link TEXT,ordem INTEGER NOT NULL DEFAULT 0,ativo INTEGER NOT NULL DEFAULT 1);
    CREATE TABLE IF NOT EXISTS grupos_opcoes(id INTEGER PRIMARY KEY AUTOINCREMENT,produto_id INTEGER NOT NULL,nome TEXT NOT NULL,tipo TEXT NOT NULL DEFAULT 'multipla',obrigatorio INTEGER NOT NULL DEFAULT 0,ativo INTEGER NOT NULL DEFAULT 1,FOREIGN KEY(produto_id) REFERENCES produtos(id_produto) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS opcoes_produto(id INTEGER PRIMARY KEY AUTOINCREMENT,grupo_id INTEGER NOT NULL,nome TEXT NOT NULL,preco REAL NOT NULL DEFAULT 0,ativo INTEGER NOT NULL DEFAULT 1,FOREIGN KEY(grupo_id) REFERENCES grupos_opcoes(id) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS promocao_geral(id INTEGER PRIMARY KEY CHECK(id=1),percentual REAL NOT NULL,inicio TEXT,fim TEXT,ativo INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS produtos_destaque(produto_id INTEGER PRIMARY KEY, ativo INTEGER NOT NULL DEFAULT 1, FOREIGN KEY(produto_id) REFERENCES produtos(id_produto) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS imagens_produto(id INTEGER PRIMARY KEY AUTOINCREMENT,produto_id INTEGER NOT NULL,arquivo TEXT NOT NULL,ordem INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(produto_id) REFERENCES produtos(id_produto) ON DELETE CASCADE);
    CREATE TABLE IF NOT EXISTS produtos_excluidos_promocao (
    produto_id INTEGER PRIMARY KEY,
    FOREIGN KEY(produto_id)
        REFERENCES produtos(id_produto)
        ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS categorias_excluidas_promocao (
        categoria_id INTEGER PRIMARY KEY,
        FOREIGN KEY (categoria_id)
            REFERENCES categorias(id_categoria)
            ON DELETE CASCADE
    );
    CREATE TABLE IF NOT EXISTS imagens_combo (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    combo_id INTEGER NOT NULL,
    arquivo TEXT NOT NULL,
    ordem INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(combo_id)
        REFERENCES combos(id_combo)
        ON DELETE CASCADE
);
    ''')

    # Adicionar limite de quantidade aos grupos existentes
    colunas = {
        coluna["name"]
        for coluna in c.execute(
            "PRAGMA table_info(grupos_opcoes)"
        ).fetchall()
    }

    if "quantidade_maxima" not in colunas:
        c.execute("""
            ALTER TABLE grupos_opcoes
            ADD COLUMN quantidade_maxima INTEGER
        """)

    c.commit()
    c.close()

@bp.post('/admin/produtos/<int:produto_id>/destaque')
def destaque_toggle(produto_id):
    r=require_admin()
    if r:return r
    c=db()
    existe=c.execute('SELECT produto_id FROM produtos_destaque WHERE produto_id=?',(produto_id,)).fetchone()
    if existe:
        c.execute('DELETE FROM produtos_destaque WHERE produto_id=?',(produto_id,))
        flash('Produto removido dos destaques da página inicial.','success')
    else:
        c.execute('INSERT INTO produtos_destaque(produto_id,ativo) VALUES(?,1)',(produto_id,))
        flash('Produto adicionado aos destaques da página inicial.','success')
    c.commit(); c.close()
    return redirect(url_for('admin_produtos'))

@bp.post('/admin/opcoes/grupo/<int:grupo_id>/status')
def grupo_status(grupo_id):
    r=require_admin()
    if r:return r
    c=db(); row=c.execute('SELECT produto_id FROM grupos_opcoes WHERE id=?',(grupo_id,)).fetchone()
    if not row: c.close(); flash('Grupo não encontrado.','erro'); return redirect(url_for('admin_produtos'))
    c.execute('UPDATE grupos_opcoes SET ativo=1-ativo WHERE id=?',(grupo_id,)); c.commit(); pid=row['produto_id']; c.close()
    return redirect(url_for('melhorias.opcoes',produto_id=pid))




def criar_grupos_opcoes(produto_id, grupos_json):
    """Cria grupos e opções enviados junto ao cadastro do produto."""

    try:
        grupos = json.loads(grupos_json or '[]')
    except (TypeError, ValueError):
        raise ValueError('As opções do produto estão em formato inválido.')

    if not isinstance(grupos, list) or len(grupos) > 30:
        raise ValueError('Cadastre no máximo 30 grupos por produto.')

    c = db()

    try:
        for grupo in grupos:
            if not isinstance(grupo, dict):
                raise ValueError('Um grupo de opções está inválido.')

            nome = str(grupo.get('nome', '')).strip()
            tipo = grupo.get('tipo', 'multipla')
            obrigatorio = 1 if grupo.get('obrigatorio') else 0

            quantidade_maxima = None

            if tipo == 'limite':
                try:
                    quantidade_maxima = int(
                        grupo.get('quantidade_maxima')
                    )
                    if quantidade_maxima < 1:
                        raise ValueError
                except (TypeError, ValueError):
                    raise ValueError(
                        'Informe uma quantidade máxima válida.'
                    )

            if not nome or tipo not in ('unica', 'multipla', 'limite'):
                raise ValueError(
                    'Confira o nome e o tipo de cada grupo de opções.'
                )

            cur = c.execute("""
                INSERT INTO grupos_opcoes (
                    produto_id,
                    nome,
                    tipo,
                    quantidade_maxima,
                    obrigatorio,
                    ativo
                )
                VALUES (?, ?, ?, ?, ?, 1)
            """, (
                produto_id,
                nome,
                tipo,
                quantidade_maxima,
                obrigatorio
            ))

            grupo_id = cur.lastrowid
            opcoes = grupo.get('opcoes', [])

            if not isinstance(opcoes, list) or len(opcoes) > 100:
                raise ValueError(
                    'Cada grupo pode ter até 100 opções.'
                )

            for opcao in opcoes:
                if not isinstance(opcao, dict):
                    raise ValueError('Uma opção está inválida.')

                nome_op = str(opcao.get('nome', '')).strip()

                try:
                    preco = float(opcao.get('preco', 0))
                except (TypeError, ValueError):
                    raise ValueError('Preço adicional inválido.')

                if not nome_op or preco < 0 or not math.isfinite(preco):
                    raise ValueError(
                        'Confira o nome e o preço das opções.'
                    )

                c.execute("""
                    INSERT INTO opcoes_produto (
                        grupo_id, nome, preco, ativo
                    )
                    VALUES (?, ?, ?, 1)
                """, (
                    grupo_id,
                    nome_op,
                    round(preco, 2)
                ))

        c.commit()

    except Exception:
        c.rollback()
        raise

    finally:
        c.close()




def obter_opcoes_selecionadas(produto_id, ids_selecionados):
    """Valida as opções selecionadas e devolve nomes, grupos e preços."""

    ids = []

    for valor in ids_selecionados or []:
        try:
            id_opcao = int(valor)

            if id_opcao <= 0:
                raise ValueError

            ids.append(id_opcao)

        except (TypeError, ValueError):
            raise ValueError(
                "Uma das opções selecionadas é inválida."
            )

    # Remove IDs repetidos
    ids = list(dict.fromkeys(ids))

    c = db()

    try:
        grupos = c.execute(
            """
            SELECT *
            FROM grupos_opcoes
            WHERE produto_id = ?
              AND ativo = 1
            """,
            (produto_id,)
        ).fetchall()

        selecionadas = []

        if ids:
            marks = ",".join("?" for _ in ids)

            sql = f"""
                SELECT
                    o.id,
                    o.nome,
                    o.preco,
                    o.grupo_id,
                    g.nome AS grupo_nome,
                    g.tipo,
                    g.obrigatorio
                FROM opcoes_produto o
                JOIN grupos_opcoes g
                    ON g.id = o.grupo_id
                WHERE o.id IN ({marks})
                  AND o.ativo = 1
                  AND g.ativo = 1
                  AND g.produto_id = ?
            """

            selecionadas = c.execute(
                sql,
                (*ids, produto_id)
            ).fetchall()

            if len(selecionadas) != len(ids):
                raise ValueError(
                    "Uma opção selecionada não está mais disponível."
                )

        por_grupo = {}

        for opcao in selecionadas:
            grupo_id = opcao["grupo_id"]

            por_grupo.setdefault(
                grupo_id,
                []
            ).append(opcao)

        for grupo in grupos:

            escolhidas = por_grupo.get(
                grupo["id"],
                []
            )

            tipo = grupo["tipo"]

            if tipo not in ("unica", "multipla", "limite"):
                raise ValueError(
                    f'Tipo de seleção inválido em {grupo["nome"]}.'
                )

            if grupo["obrigatorio"] and not escolhidas:
                raise ValueError(
                    f'Selecione uma opção em {grupo["nome"]}.'
                )

            if tipo == "unica" and len(escolhidas) > 1:
                raise ValueError(
                    f'Escolha apenas uma opção em {grupo["nome"]}.'
                )

            if tipo == "limite":

                try:
                    quantidade_maxima = int(
                        grupo["quantidade_maxima"]
                    )

                    if quantidade_maxima < 1:
                        raise ValueError

                except (TypeError, ValueError):
                    raise ValueError(
                        f'Limite de opções inválido em {grupo["nome"]}.'
                    )

                if len(escolhidas) > quantidade_maxima:
                    raise ValueError(
                        f'Você pode selecionar no máximo '
                        f'{quantidade_maxima} opções em {grupo["nome"]}.'
                    )

        return [
            dict(opcao)
            for opcao in selecionadas
        ]

    finally:
        c.close()


def garantir_colunas_banners(c):
    colunas = {
        coluna["name"]
        for coluna in c.execute("PRAGMA table_info(banners)").fetchall()
    }

    novas_colunas = {
        "subtitulo": "TEXT DEFAULT ''",
        "imagem_desktop": "TEXT",
        "imagem_mobile": "TEXT",
    }

    for nome, tipo in novas_colunas.items():
        if nome not in colunas:
            c.execute(
                f"ALTER TABLE banners ADD COLUMN {nome} {tipo}"
            )

    # Aproveitar a imagem antiga nos dois formatos.
    c.execute("""
        UPDATE banners
        SET imagem_desktop = imagem
        WHERE imagem_desktop IS NULL OR imagem_desktop = ''
    """)

    c.execute("""
        UPDATE banners
        SET imagem_mobile = imagem
        WHERE imagem_mobile IS NULL OR imagem_mobile = ''
    """)

    c.commit()

# ============================================================
# BANNERS DA PÁGINA INICIAL
# ============================================================

def salvar_imagem_banner(arquivo):
    if not arquivo or not arquivo.filename:
        return None, "Selecione uma imagem."

    ext = os.path.splitext(
        secure_filename(arquivo.filename)
    )[1].lower()

    if ext not in ALLOWED:
        return None, "Formato inválido. Use JPG, PNG ou WEBP."

    pasta = os.path.join(
        current_app.static_folder,
        "imagens"
    )

    os.makedirs(pasta, exist_ok=True)

    nome = uuid.uuid4().hex + ext

    arquivo.save(os.path.join(pasta, nome))

    return nome, None


def excluir_imagem_banner(nome):
    if not nome:
        return

    caminho = os.path.join(
        current_app.static_folder,
        "imagens",
        nome
    )

    try:
        if os.path.isfile(caminho):
            os.remove(caminho)
    except OSError:
        pass


# ============================================================
# LISTAR E CADASTRAR BANNERS
# ============================================================

@bp.route('/admin/banners', methods=['GET', 'POST'])
def banners():

    r = require_admin()
    if r:
        return r

    c = db()
    garantir_colunas_banners(c)

    if request.method == 'POST':

        titulo = request.form.get('titulo', '').strip()
        subtitulo = request.form.get('subtitulo', '').strip()

        
        arquivo_desktop = request.files.get('imagem_desktop')
        arquivo_mobile = request.files.get('imagem_mobile')

        tem_desktop = (
            arquivo_desktop and arquivo_desktop.filename
        )

        tem_mobile = (
            arquivo_mobile and arquivo_mobile.filename
        )

        if not tem_desktop and not tem_mobile:
            flash(
                'Selecione pelo menos uma imagem para o banner.',
                'erro'
            )

        else:
            imagem_desktop = None
            imagem_mobile = None

            if tem_desktop and tem_mobile:

                imagem_desktop, erro_desktop = salvar_imagem_banner(
                    arquivo_desktop
                )

                if erro_desktop:
                    flash(erro_desktop, 'erro')
                else:
                    imagem_mobile, erro_mobile = salvar_imagem_banner(
                        arquivo_mobile
                    )

                    if erro_mobile:
                        excluir_imagem_banner(imagem_desktop)
                        imagem_desktop = None
                        flash(erro_mobile, 'erro')

            elif tem_desktop:
                imagem_desktop, erro = salvar_imagem_banner(
                    arquivo_desktop
                )

                if erro:
                    flash(erro, 'erro')
                else:
                    imagem_mobile = imagem_desktop

            else:
                imagem_mobile, erro = salvar_imagem_banner(
                    arquivo_mobile
                )

                if erro:
                    flash(erro, 'erro')
                else:
                    imagem_desktop = imagem_mobile

            if imagem_desktop and imagem_mobile:

                ordem = c.execute("""
                    SELECT COALESCE(MAX(ordem), -1) + 1
                    FROM banners
                """).fetchone()[0]

                c.execute("""
                    INSERT INTO banners (
                        titulo,
                        imagem,
                        link,
                        ordem,
                        ativo,
                        subtitulo,
                        imagem_desktop,
                        imagem_mobile
                    )
                    VALUES (?, ?, '', ?, 1, ?, ?, ?)
                """, (
                    titulo,
                    imagem_desktop,
                    ordem,
                    subtitulo,
                    imagem_desktop,
                    imagem_mobile
                ))

                c.commit()

                flash(
                    'Banner cadastrado com sucesso.',
                    'success'
                )


        return redirect(url_for('melhorias.banners'))

    rows = c.execute("""
        SELECT *
        FROM banners
        ORDER BY ordem, id
    """).fetchall()

    c.close()

    return render_template(
        'melhorias_banners.html',
        banners=rows
    )


# ============================================================
# EDITAR BANNER
# ============================================================

@bp.route('/admin/banners/<int:id>/editar', methods=['GET', 'POST'])
def banner_edit(id):

    r = require_admin()
    if r:
        return r

    c = db()
    garantir_colunas_banners(c)

    row = c.execute(
        'SELECT * FROM banners WHERE id=?',
        (id,)
    ).fetchone()

    if not row:
        c.close()

        flash('Banner não encontrado.', 'erro')

        return redirect(url_for('melhorias.banners'))

    if request.method == 'POST':

        titulo = request.form.get('titulo', '').strip()
        subtitulo = request.form.get('subtitulo', '').strip()

        imagem_desktop = row['imagem_desktop'] or row['imagem']
        imagem_mobile = row['imagem_mobile'] or row['imagem']

        arquivo_desktop = request.files.get('imagem_desktop')
        arquivo_mobile = request.files.get('imagem_mobile')

        novas_imagens = []

        # Nova imagem desktop
        if arquivo_desktop and arquivo_desktop.filename:

            nova, erro = salvar_imagem_banner(arquivo_desktop)

            if erro:
                c.close()
                flash(erro, 'erro')

                return redirect(
                    url_for('melhorias.banner_edit', id=id)
                )

            imagem_desktop = nova
            novas_imagens.append(nova)

        # Nova imagem mobile
        if arquivo_mobile and arquivo_mobile.filename:

            nova, erro = salvar_imagem_banner(arquivo_mobile)

            if erro:
                for nome in novas_imagens:
                    excluir_imagem_banner(nome)

                c.close()
                flash(erro, 'erro')

                return redirect(
                    url_for('melhorias.banner_edit', id=id)
                )

            imagem_mobile = nova
            novas_imagens.append(nova)

        c.execute("""
            UPDATE banners
            SET
                titulo=?,
                subtitulo=?,
                imagem=?,
                imagem_desktop=?,
                imagem_mobile=?,
                link=''
            WHERE id=?
        """, (
            titulo,
            subtitulo,
            imagem_desktop,
            imagem_desktop,
            imagem_mobile,
            id
        ))

        c.commit()
        c.close()

        # Excluir imagens antigas que foram substituídas.
        if imagem_desktop != row['imagem_desktop']:
            excluir_imagem_banner(row['imagem_desktop'])

        if imagem_mobile != row['imagem_mobile']:
            excluir_imagem_banner(row['imagem_mobile'])

        flash('Banner atualizado com sucesso.', 'success')

        return redirect(url_for('melhorias.banners'))

    c.close()

    return render_template(
        'melhorias_banner_editar.html',
        banner=row
    )


# ============================================================
# ATIVAR / DESATIVAR
# ============================================================

@bp.post('/admin/banners/<int:id>/status')
def banner_status(id):

    r = require_admin()
    if r:
        return r

    c = db()

    c.execute(
        'UPDATE banners SET ativo=1-ativo WHERE id=?',
        (id,)
    )

    c.commit()
    c.close()

    return redirect(url_for('melhorias.banners'))


# ============================================================
# EXCLUIR BANNER
# ============================================================

@bp.post('/admin/banners/<int:id>/excluir')
def banner_delete(id):

    r = require_admin()
    if r:
        return r

    c = db()
    garantir_colunas_banners(c)

    row = c.execute("""
        SELECT imagem, imagem_desktop, imagem_mobile
        FROM banners
        WHERE id=?
    """, (id,)).fetchone()

    c.execute(
        'DELETE FROM banners WHERE id=?',
        (id,)
    )

    c.commit()
    c.close()

    if row:

        imagens = {
            row['imagem'],
            row['imagem_desktop'],
            row['imagem_mobile']
        }

        for nome in imagens:
            excluir_imagem_banner(nome)

    flash('Banner excluído.', 'success')

    return redirect(url_for('melhorias.banners'))


# ============================================================
# REORDENAR BANNERS POR ARRASTAR
# ============================================================

@bp.post('/admin/banners/reordenar')
def banner_reordenar():

    r = require_admin()
    if r:
        return r

    dados = request.get_json(silent=True) or {}
    ids = dados.get('ids')

    if not isinstance(ids, list):
        return jsonify({
            'sucesso': False,
            'mensagem': 'Ordem inválida.'
        }), 400

    try:
        ids = [int(i) for i in ids]
    except (TypeError, ValueError):
        return jsonify({
            'sucesso': False,
            'mensagem': 'IDs inválidos.'
        }), 400

    if len(ids) != len(set(ids)):
        return jsonify({
            'sucesso': False,
            'mensagem': 'Existem IDs repetidos.'
        }), 400

    c = db()

    existentes = {
        row['id']
        for row in c.execute(
            'SELECT id FROM banners'
        ).fetchall()
    }

    if set(ids) != existentes:
        c.close()

        return jsonify({
            'sucesso': False,
            'mensagem': 'A lista de banners foi alterada. Atualize a página.'
        }), 400

    for posicao, banner_id in enumerate(ids):
        c.execute(
            'UPDATE banners SET ordem=? WHERE id=?',
            (posicao, banner_id)
        )

    c.commit()
    c.close()

    return jsonify({
        'sucesso': True
    })

@bp.route('/admin/produtos/<int:produto_id>/opcoes',methods=['GET','POST'])
def opcoes(produto_id):
    r=require_admin()
    if r:return r
    c=db(); p=c.execute('SELECT * FROM produtos WHERE id_produto=?',(produto_id,)).fetchone()
    if not p: c.close(); flash('Produto não encontrado.','erro'); return redirect(url_for('admin_produtos'))
    if request.method == 'POST':
        nome = request.form.get('nome', '').strip()
        tipo = request.form.get('tipo', 'multipla')

        quantidade_maxima = None

        if tipo == 'limite':
            try:
                quantidade_maxima = int(
                    request.form.get('quantidade_maxima', '')
                )
                if quantidade_maxima < 1:
                    raise ValueError
            except (TypeError, ValueError):
                flash('Informe uma quantidade máxima válida.', 'erro')
                c.close()
                return redirect(url_for(
                    'melhorias.opcoes',
                    produto_id=produto_id
                ))

        if not nome or tipo not in ('unica', 'multipla', 'limite'):
            flash('Informe nome e tipo válidos.', 'erro')
        else:
            c.execute("""
                INSERT INTO grupos_opcoes (
                    produto_id,
                    nome,
                    tipo,
                    quantidade_maxima,
                    obrigatorio
                )
                VALUES (?, ?, ?, ?, ?)
            """, (
                produto_id,
                nome,
                tipo,
                quantidade_maxima,
                1 if request.form.get('obrigatorio') else 0
            ))

            c.commit()
            flash('Grupo criado. Agora adicione as opções.', 'success')

        c.close()
        return redirect(url_for(
            'melhorias.opcoes',
            produto_id=produto_id
        ))
    grupos=c.execute('SELECT * FROM grupos_opcoes WHERE produto_id=? ORDER BY id',(produto_id,)).fetchall()
    dados=[]
    for g in grupos: dados.append((g,c.execute('SELECT * FROM opcoes_produto WHERE grupo_id=? ORDER BY id',(g['id'],)).fetchall()))
    c.close(); return render_template('melhorias_opcoes.html',produto=p,grupos=dados)

@bp.post('/admin/opcoes/<int:grupo_id>/adicionar')
def add_opcao(grupo_id):
    r=require_admin()
    if r:return r
    nome=request.form.get('nome','').strip()
    try: preco=float(request.form.get('preco','0').replace(',','.'))
    except ValueError: preco=-1
    c=db(); g=c.execute('SELECT produto_id FROM grupos_opcoes WHERE id=?',(grupo_id,)).fetchone()
    if not g: c.close(); return redirect(url_for('admin_produtos'))
    if not nome or not math.isfinite(preco) or preco<0: flash('Nome e preço adicional inválidos.','erro')
    else: c.execute('INSERT INTO opcoes_produto(grupo_id,nome,preco) VALUES(?,?,?)',(grupo_id,nome,preco)); c.commit(); flash('Opção adicionada.','success')
    pid=g['produto_id']; c.close(); return redirect(url_for('melhorias.opcoes',produto_id=pid))

@bp.post('/admin/opcoes/<int:id>/status')
def opcao_status(id):

    r = require_admin()
    if r:
        return r

    c = db()

    try:
        row = c.execute("""
            SELECT g.produto_id
            FROM opcoes_produto o
            JOIN grupos_opcoes g ON g.id = o.grupo_id
            WHERE o.id = ?
        """, (id,)).fetchone()

        if not row:
            flash("Opção não encontrada.", "erro")
            return redirect(url_for("admin_produtos"))

        c.execute("""
            UPDATE opcoes_produto
            SET ativo = 1 - ativo
            WHERE id = ?
        """, (id,))

        c.commit()

        produto_id = row["produto_id"]

    finally:
        c.close()

    return redirect(
        url_for(
            "melhorias.opcoes",
            produto_id=produto_id
        )
    )


def preco_promocional_geral(produto):
    """
    Retorna o preço com promoção geral.

    Não aplica o desconto quando:
    - a promoção não está ativa;
    - o produto foi excluído individualmente;
    - a categoria do produto foi excluída;
    - o produto está inativo.
    """

    try:
        estado = estado_promocao_geral()

        if not estado["ativa"]:
            return None

        produto_id = int(produto["id_produto"])

        # Exclusão individual
        if produto_id in estado["excluidos"]:
            return None

        # Produtos inativos não participam
        if "ativo" in produto.keys() and produto["ativo"] != 1:
            return None

        # Identifica a categoria do produto
        if "categoria_id" in produto.keys():
            categoria_id = produto["categoria_id"]
        else:
            # Compatibilidade com consultas que não trazem categoria_id
            c = db()

            try:
                row = c.execute("""
                    SELECT categoria_id
                    FROM produtos
                    WHERE id_produto = ?
                """, (produto_id,)).fetchone()

                categoria_id = (
                    row["categoria_id"] if row else None
                )
            finally:
                c.close()

        # Exclusão por categoria
        if categoria_id is not None:
            if int(categoria_id) in estado["categorias_excluidas"]:
                return None

        preco = float(produto["preco"])
        percentual = float(estado["promo"]["percentual"])

        if preco <= 0:
            return None

        return round(
            preco * (1 - percentual / 100),
            2
        )

    except (KeyError, TypeError, ValueError, AttributeError):
        return None

def estado_promocao_geral():
    if hasattr(g, "_estado_promocao_geral"):
        return g._estado_promocao_geral

    c = db()

    try:
        promo = c.execute("""
            SELECT *
            FROM promocao_geral
            WHERE id = 1
        """).fetchone()

        produtos_excluidos = c.execute("""
            SELECT produto_id
            FROM produtos_excluidos_promocao
        """).fetchall()

        categorias_excluidas = c.execute("""
            SELECT categoria_id
            FROM categorias_excluidas_promocao
        """).fetchall()

        excluidos = {
            int(row["produto_id"])
            for row in produtos_excluidos
        }

        categorias = {
            int(row["categoria_id"])
            for row in categorias_excluidas
        }

        ativa = False

        if promo and int(promo["ativo"]) == 1:
            agora = datetime.now(
                ZoneInfo("America/Sao_Paulo")
            ).replace(tzinfo=None)

            inicio = (
                datetime.fromisoformat(promo["inicio"])
                if promo["inicio"]
                else None
            )

            fim = (
                datetime.fromisoformat(promo["fim"])
                if promo["fim"]
                else None
            )

            dentro_do_periodo = True

            if inicio and agora < inicio:
                dentro_do_periodo = False

            if fim and agora > fim:
                dentro_do_periodo = False

            ativa = (
                dentro_do_periodo
                and 0 < float(promo["percentual"]) < 100
            )

        resultado = {
            "promo": dict(promo) if promo else None,
            "ativa": ativa,
            "excluidos": excluidos,
            "categorias_excluidas": categorias
        }

        g._estado_promocao_geral = resultado

        return resultado

    finally:
        c.close()


@bp.route(
    "/admin/promocao-geral",
    methods=["GET", "POST"]
)
def promo_geral():

    r = require_admin()

    if r:
        return r

    c = db()

    if request.method == "POST":

        try:
            percentual = float(
                request.form.get(
                    "percentual", ""
                ).replace(",", ".")
            )

            inicio = request.form.get("inicio") or None
            fim = request.form.get("fim") or None

            if not math.isfinite(percentual) or not 0 < percentual < 100:
                raise ValueError(
                    "O desconto deve estar entre 0 e 100."
                )

            inicio_dt = (
                datetime.fromisoformat(inicio)
                if inicio else None
            )

            fim_dt = (
                datetime.fromisoformat(fim)
                if fim else None
            )

            if inicio_dt and fim_dt and fim_dt <= inicio_dt:
                raise ValueError(
                    "O término precisa ser posterior ao início."
                )

            # ==========================================
            # PRODUTOS EXCLUÍDOS
            # ==========================================

            ids_excluidos = []

            for valor in request.form.getlist("produtos_excluidos"):

                try:
                    produto_id = int(valor)
                except (TypeError, ValueError):
                    raise ValueError(
                        "Um produto excluído é inválido."
                    )

                if produto_id <= 0:
                    raise ValueError(
                        "Um produto excluído é inválido."
                    )

                ids_excluidos.append(produto_id)

            ids_excluidos = sorted(set(ids_excluidos))

            if ids_excluidos:

                placeholders = ",".join(
                    "?" for _ in ids_excluidos
                )

                encontrados = c.execute(
                    f"""
                    SELECT id_produto
                    FROM produtos
                    WHERE id_produto IN ({placeholders})
                    """,
                    ids_excluidos
                ).fetchall()

                if len(encontrados) != len(ids_excluidos):
                    raise ValueError(
                        "Um dos produtos selecionados não existe."
                    )

            # ==========================================
            # CATEGORIAS EXCLUÍDAS
            # ==========================================

            ids_categorias_excluidas = []

            for valor in request.form.getlist(
                "categorias_excluidas"
            ):

                try:
                    categoria_id = int(valor)
                except (TypeError, ValueError):
                    raise ValueError(
                        "Uma categoria excluída é inválida."
                    )

                if categoria_id <= 0:
                    raise ValueError(
                        "Uma categoria excluída é inválida."
                    )

                ids_categorias_excluidas.append(
                    categoria_id
                )

            ids_categorias_excluidas = sorted(
                set(ids_categorias_excluidas)
            )

            if ids_categorias_excluidas:

                placeholders = ",".join(
                    "?" for _ in ids_categorias_excluidas
                )

                encontradas = c.execute(
                    f"""
                    SELECT id_categoria
                    FROM categorias
                    WHERE id_categoria IN ({placeholders})
                    """,
                    ids_categorias_excluidas
                ).fetchall()

                if len(encontradas) != len(
                    ids_categorias_excluidas
                ):
                    raise ValueError(
                        "Uma das categorias selecionadas não existe."
                    )

            # ==========================================
            # SALVAR TUDO EM UMA TRANSAÇÃO
            # ==========================================

            c.execute("BEGIN")

            c.execute("""
                INSERT INTO promocao_geral (
                    id,
                    percentual,
                    inicio,
                    fim,
                    ativo
                )
                VALUES (1, ?, ?, ?, ?)

                ON CONFLICT(id) DO UPDATE SET
                    percentual = excluded.percentual,
                    inicio = excluded.inicio,
                    fim = excluded.fim,
                    ativo = excluded.ativo
            """, (
                percentual,
                inicio_dt.strftime("%Y-%m-%dT%H:%M")
                if inicio_dt else None,
                fim_dt.strftime("%Y-%m-%dT%H:%M")
                if fim_dt else None,
                1 if request.form.get("ativo") else 0
            ))

            # Substituir exclusões individuais
            c.execute("""
                DELETE FROM produtos_excluidos_promocao
            """)

            for produto_id in ids_excluidos:
                c.execute("""
                    INSERT INTO produtos_excluidos_promocao (
                        produto_id
                    )
                    VALUES (?)
                """, (produto_id,))

            # Substituir exclusões por categoria
            c.execute("""
                DELETE FROM categorias_excluidas_promocao
            """)

            for categoria_id in ids_categorias_excluidas:
                c.execute("""
                    INSERT INTO categorias_excluidas_promocao (
                        categoria_id
                    )
                    VALUES (?)
                """, (categoria_id,))

            c.commit()

            # Limpar o estado antigo armazenado na requisição
            if hasattr(g, "_estado_promocao_geral"):
                del g._estado_promocao_geral

            flash(
                "Promoção geral salva com sucesso.",
                "success"
            )

        except (ValueError, TypeError) as erro:

            c.rollback()

            flash(str(erro), "erro")

        except Exception:

            c.rollback()

            current_app.logger.exception(
                "Erro ao salvar promoção geral."
            )

            flash(
                "Não foi possível salvar a promoção.",
                "erro"
            )

        finally:
            c.close()

        return redirect(
            url_for("melhorias.promo_geral")
        )

    # ==========================================
    # CARREGAR DADOS DO FORMULÁRIO
    # ==========================================

    promo = c.execute("""
        SELECT *
        FROM promocao_geral
        WHERE id = 1
    """).fetchone()

    excluidos = c.execute("""
        SELECT produto_id
        FROM produtos_excluidos_promocao
    """).fetchall()

    categorias_excluidas = c.execute("""
        SELECT categoria_id
        FROM categorias_excluidas_promocao
    """).fetchall()

    produtos = c.execute("""
        SELECT
            id_produto,
            nome_produto,
            preco,
            categoria_id
        FROM produtos
        ORDER BY nome_produto
    """).fetchall()

    categorias = c.execute("""
        SELECT
            id_categoria,
            nome_categoria
        FROM categorias
        ORDER BY nome_categoria
    """).fetchall()

    c.close()

    return render_template(
        "melhorias_promo.html",
        promo=promo,
        produtos=produtos,
        categorias=categorias,
        produtos_excluidos={
            int(row["produto_id"])
            for row in excluidos
        },
        categorias_excluidas={
            int(row["categoria_id"])
            for row in categorias_excluidas
        }
    )

@bp.app_context_processor
def global_discount():

    estado = estado_promocao_geral()

    def preco_loja(produto):
        return preco_promocional_geral(produto)

    return {
        "preco_promocao_geral": preco_loja,
        "promocao_geral_ativa": (
            estado["promo"]
            if estado["ativa"] else None
        )
    }

def salvar_imagens_produto(produto_id, arquivos):
    """Salva imagens adicionais para a galeria de um produto."""

    c = db()
    arquivos_salvos = []

    try:
        pasta = os.path.join(
            current_app.static_folder,
            "imagens"
        )

        os.makedirs(pasta, exist_ok=True)

        for arquivo in arquivos or []:

            if not arquivo or not arquivo.filename:
                continue

            ext = os.path.splitext(
                secure_filename(arquivo.filename)
            )[1].lower()

            if ext not in ALLOWED:
                raise ValueError(
                    "Use imagens JPG, PNG ou WEBP na galeria."
                )

            nome = uuid.uuid4().hex + ext

            caminho = os.path.join(
                pasta,
                nome
            )

            arquivo.save(caminho)
            arquivos_salvos.append(nome)

            ordem = c.execute("""
                SELECT COALESCE(MAX(ordem), 0) + 1
                FROM imagens_produto
                WHERE produto_id = ?
            """, (produto_id,)).fetchone()[0]

            c.execute("""
                INSERT INTO imagens_produto (
                    produto_id,
                    arquivo,
                    ordem
                )
                VALUES (?, ?, ?)
            """, (
                produto_id,
                nome,
                ordem
            ))

        c.commit()

    except Exception:
        c.rollback()

        for nome in arquivos_salvos:
            caminho = os.path.join(
                current_app.static_folder,
                "imagens",
                nome
            )

            try:
                if os.path.isfile(caminho):
                    os.remove(caminho)
            except OSError:
                current_app.logger.exception(
                    "Erro ao remover arquivo de imagem."
                )

        raise

    finally:
        c.close()
# ============================================================
# IMAGENS ADICIONAIS DOS COMBOS
# ============================================================

def salvar_imagens_combo(combo_id, arquivos):
    """Salva imagens adicionais para a galeria de um combo."""

    c = db()
    arquivos_salvos = []

    try:
        pasta = os.path.join(
            current_app.static_folder,
            "imagens"
        )

        os.makedirs(pasta, exist_ok=True)

        for arquivo in arquivos or []:

            if not arquivo or not arquivo.filename:
                continue

            ext = os.path.splitext(
                secure_filename(arquivo.filename)
            )[1].lower()

            if ext not in ALLOWED:
                raise ValueError(
                    "Use imagens JPG, PNG ou WEBP na galeria."
                )

            nome = uuid.uuid4().hex + ext

            caminho = os.path.join(
                pasta,
                nome
            )

            arquivo.save(caminho)
            arquivos_salvos.append(nome)

            ordem = c.execute("""
                SELECT COALESCE(MAX(ordem), 0) + 1
                FROM imagens_combo
                WHERE combo_id = ?
            """, (combo_id,)).fetchone()[0]

            c.execute("""
                INSERT INTO imagens_combo (
                    combo_id,
                    arquivo,
                    ordem
                )
                VALUES (?, ?, ?)
            """, (
                combo_id,
                nome,
                ordem
            ))

        c.commit()

    except Exception:
        c.rollback()

        for nome in arquivos_salvos:
            excluir_imagem_combo_arquivo(nome)

        raise

    finally:
        c.close()


def listar_imagens_combo(combo_id):
    """Lista as imagens adicionais de um combo."""

    c = db()

    try:
        return c.execute("""
            SELECT *
            FROM imagens_combo
            WHERE combo_id = ?
            ORDER BY ordem, id
        """, (combo_id,)).fetchall()

    finally:
        c.close()


def excluir_imagem_combo_arquivo(nome):
    """Remove o arquivo de imagem do combo."""

    if not nome:
        return

    caminho = os.path.join(
        current_app.static_folder,
        "imagens",
        nome
    )

    try:
        if os.path.isfile(caminho):
            os.remove(caminho)

    except OSError:
        current_app.logger.exception(
            "Erro ao remover imagem do combo."
        )


def excluir_imagem_combo(imagem_id, combo_id):
    """Remove uma imagem específica da galeria de um combo."""

    c = db()

    try:
        row = c.execute("""
            SELECT arquivo
            FROM imagens_combo
            WHERE id = ?
              AND combo_id = ?
        """, (
            imagem_id,
            combo_id
        )).fetchone()

        if not row:
            return False

        c.execute("""
            DELETE FROM imagens_combo
            WHERE id = ?
              AND combo_id = ?
        """, (
            imagem_id,
            combo_id
        ))

        c.commit()

        excluir_imagem_combo_arquivo(
            row["arquivo"]
        )

        return True

    finally:
        c.close()

@bp.post(
    "/admin/combos/<int:combo_id>/imagens/<int:imagem_id>/excluir"
)
def imagem_combo_excluir(combo_id, imagem_id):

    r = require_admin()

    if r:
        return r

    removida = excluir_imagem_combo(
        imagem_id,
        combo_id
    )

    if removida:
        flash(
            "Imagem removida da galeria do combo.",
            "success"
        )
    else:
        flash(
            "Imagem não encontrada.",
            "erro"
        )

    return redirect(
        url_for(
            "admin_editar_combo",
            id_combo=combo_id
        )
    )


def listar_imagens_produto(produto_id):
    c=db()
    try: return c.execute('SELECT * FROM imagens_produto WHERE produto_id=? ORDER BY ordem,id',(produto_id,)).fetchall()
    finally: c.close()

def excluir_imagem_produto(imagem_id, produto_id):
    c=db()
    try:
        row=c.execute('SELECT arquivo FROM imagens_produto WHERE id=? AND produto_id=?',(imagem_id,produto_id)).fetchone()
        if not row: return False
        c.execute('DELETE FROM imagens_produto WHERE id=?',(imagem_id,)); c.commit()
        try: os.remove(os.path.join(current_app.static_folder,'imagens',row['arquivo']))
        except OSError: pass
        return True
    finally: c.close()

@bp.post('/admin/produtos/<int:produto_id>/imagens/<int:imagem_id>/excluir')
def imagem_excluir(produto_id, imagem_id):

    r = require_admin()
    if r:
        return r

    removida = excluir_imagem_produto(
        imagem_id,
        produto_id
    )

    if removida:
        flash("Imagem removida da galeria.", "success")
    else:
        flash("Imagem não encontrada.", "erro")

    return redirect(
        url_for("editar_produto", id_produtos=produto_id)
    )

@bp.post(
    '/admin/produtos/<int:produto_id>/imagens/<int:imagem_id>/principal'
)
def imagem_definir_principal(produto_id, imagem_id):

    r = require_admin()
    if r:
        return r

    c = db()

    try:
        c.execute("BEGIN")

        produto = c.execute("""
            SELECT imagem
            FROM produtos
            WHERE id_produto = ?
        """, (produto_id,)).fetchone()

        imagem = c.execute("""
            SELECT id, arquivo
            FROM imagens_produto
            WHERE id = ?
              AND produto_id = ?
        """, (imagem_id, produto_id)).fetchone()

        if not produto or not imagem:
            c.rollback()
            flash("Produto ou imagem não encontrado.", "erro")
            return redirect(
                url_for("editar_produto", id_produtos=produto_id)
            )

        imagem_atual = produto["imagem"]
        imagem_escolhida = imagem["arquivo"]

        # A imagem escolhida passa a ser a principal.
        c.execute("""
            UPDATE produtos
            SET imagem = ?
            WHERE id_produto = ?
        """, (imagem_escolhida, produto_id))

        if imagem_atual:
            # A antiga principal passa para a galeria.
            c.execute("""
                UPDATE imagens_produto
                SET arquivo = ?
                WHERE id = ?
                  AND produto_id = ?
            """, (imagem_atual, imagem_id, produto_id))
        else:
            # Se não havia principal, remove o registro da galeria.
            c.execute("""
                DELETE FROM imagens_produto
                WHERE id = ?
                  AND produto_id = ?
            """, (imagem_id, produto_id))

        c.commit()

        flash("Foto principal alterada com sucesso.", "success")

    except Exception:
        c.rollback()
        current_app.logger.exception(
            "Erro ao alterar a foto principal do produto %s.",
            produto_id
        )
        flash("Não foi possível alterar a foto principal.", "erro")

    finally:
        c.close()

    return redirect(
        url_for("editar_produto", id_produtos=produto_id)
    )

@bp.route('/produto/<int:produto_id>')
def produto_detalhe(produto_id):
    c=db(); p=c.execute('SELECT * FROM produtos WHERE id_produto=? AND ativo=1',(produto_id,)).fetchone()
    if not p: c.close(); flash('Produto não encontrado.','erro'); return redirect(url_for('produtos'))
    gs=c.execute('SELECT * FROM grupos_opcoes WHERE produto_id=? AND ativo=1',(produto_id,)).fetchall(); imagens=c.execute('SELECT * FROM imagens_produto WHERE produto_id=? ORDER BY ordem,id',(produto_id,)).fetchall(); grupos=[]
    for g in gs: grupos.append((g,c.execute('SELECT * FROM opcoes_produto WHERE grupo_id=? AND ativo=1',(g['id'],)).fetchall()))
    c.close(); return render_template('melhorias_produto.html',produto=p,grupos=grupos,imagens=imagens)

@bp.route('/admin/frete-modalidade', methods=['GET', 'POST'])
def frete_modalidade():

    r = require_admin()
    if r:
        return r

    import banco

    if request.method == 'POST':

        frete_ativo = '1' if request.form.get('frete_ativo') == '1' else '0'

        banco.salvar_config({
            'frete_ativo': frete_ativo
        })

        flash('Modalidade de entrega atualizada.', 'success')

        return redirect(url_for('melhorias.frete_modalidade'))

    cfg = banco.obter_config()

    return render_template(
        'melhorias_frete.html',
        frete_ativo=cfg.get('frete_ativo', '0')
    )


def listar_grupos_opcoes(produto_id):
    """Retorna grupos e opções, incluindo o limite máximo."""

    conn = db()

    try:
        grupos = conn.execute(
            """
            SELECT
                id,
                produto_id,
                nome,
                tipo,
                obrigatorio,
                quantidade_maxima,
                ativo
            FROM grupos_opcoes
            WHERE produto_id = ?
              AND ativo = 1
            ORDER BY id
            """,
            (produto_id,)
        ).fetchall()

        resultado = []

        for grupo in grupos:
            opcoes = conn.execute(
                """
                SELECT id, grupo_id, nome, preco, ativo
                FROM opcoes_produto
                WHERE grupo_id = ?
                  AND ativo = 1
                ORDER BY id
                """,
                (grupo["id"],)
            ).fetchall()

            resultado.append({
                "id": grupo["id"],
                "nome": grupo["nome"],
                "tipo": grupo["tipo"],
                "obrigatorio": bool(grupo["obrigatorio"]),
                "quantidade_maxima": grupo["quantidade_maxima"] or 0,
                "ativo": grupo["ativo"],
                "opcoes": [
                    {
                        "id": opcao["id"],
                        "nome": opcao["nome"],
                        "preco": float(opcao["preco"]),
                        "ativo": opcao["ativo"]
                    }
                    for opcao in opcoes
                ]
            })

        return resultado

    finally:
        conn.close()



def substituir_grupos_opcoes(produto_id, grupos_json):
    """
    Substitui os grupos e opções de um produto.
    Valida os dados antes de alterar o banco.
    """
    validar_grupos_opcoes(grupos_json)

    grupos = json.loads(grupos_json or "[]")

    dados_validos = []

    for grupo in grupos:
        nome_grupo = str(grupo.get("nome", "")).strip()
        tipo = grupo.get("tipo")
        obrigatorio = bool(grupo.get("obrigatorio", False))

        quantidade_maxima = None

        if tipo == "limite":
            quantidade_maxima = int(
                grupo.get("quantidade_maxima")
            )

        opcoes_validas = []

        for opcao in grupo.get("opcoes", []):
            opcoes_validas.append({
                "nome": str(opcao.get("nome", "")).strip(),
                "preco": round(float(opcao.get("preco", 0)), 2)
            })

        dados_validos.append({
            "nome": nome_grupo,
            "tipo": tipo,
            "quantidade_maxima": quantidade_maxima,
            "obrigatorio": obrigatorio,
            "opcoes": opcoes_validas
        })

    conn = db()

    try:
        conn.execute("BEGIN")

        conn.execute(
            """
            DELETE FROM opcoes_produto
            WHERE grupo_id IN (
                SELECT id
                FROM grupos_opcoes
                WHERE produto_id = ?
            )
            """,
            (produto_id,)
        )

        conn.execute(
            """
            DELETE FROM grupos_opcoes
            WHERE produto_id = ?
            """,
            (produto_id,)
        )

        for grupo in dados_validos:
            cursor = conn.execute(
                """
                INSERT INTO grupos_opcoes
                (
                    produto_id,
                    nome,
                    tipo,
                    quantidade_maxima,
                    obrigatorio,
                    ativo
                )
                VALUES (?, ?, ?, ?, ?, 1)
                """,
                (
                    produto_id,
                    grupo["nome"],
                    grupo["tipo"],
                    grupo["quantidade_maxima"],
                    int(grupo["obrigatorio"])
                )
            )

            grupo_id = cursor.lastrowid

            for opcao in grupo["opcoes"]:
                conn.execute(
                    """
                    INSERT INTO opcoes_produto
                    (grupo_id, nome, preco, ativo)
                    VALUES (?, ?, ?, 1)
                    """,
                    (
                        grupo_id,
                        opcao["nome"],
                        opcao["preco"]
                    )
                )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()



def validar_grupos_opcoes(grupos_json):
    try:
        grupos = json.loads(grupos_json or "[]")
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Os dados das opções são inválidos.")

    if not isinstance(grupos, list) or len(grupos) > 30:
        raise ValueError("A lista de grupos é inválida.")

    for grupo in grupos:
        if not isinstance(grupo, dict):
            raise ValueError("Um dos grupos está inválido.")

        nome = str(grupo.get("nome", "")).strip()
        tipo = grupo.get("tipo")
        opcoes = grupo.get("opcoes", [])

        if not nome:
            raise ValueError("Preencha o nome de todos os grupos.")

        if tipo not in ("unica", "multipla", "limite"):
            raise ValueError("Tipo de seleção inválido.")

        if tipo == "limite":
            try:
                quantidade_maxima = int(
                    grupo.get("quantidade_maxima")
                )
                if quantidade_maxima < 1:
                    raise ValueError
            except (TypeError, ValueError):
                raise ValueError(
                    f"Informe uma quantidade máxima válida para o grupo '{nome}'."
                )

        if not isinstance(opcoes, list) or not opcoes or len(opcoes) > 100:
            raise ValueError(
                f"O grupo '{nome}' precisa ter entre 1 e 100 opções."
            )

        for opcao in opcoes:
            if not isinstance(opcao, dict):
                raise ValueError("Uma das opções está inválida.")

            nome_opcao = str(opcao.get("nome", "")).strip()

            try:
                preco = float(opcao.get("preco", 0))
            except (TypeError, ValueError):
                raise ValueError("Preço de opção inválido.")

            if not nome_opcao or not math.isfinite(preco) or preco < 0:
                raise ValueError("Nome ou preço de opção inválido.")


# ============================================================
# OPÇÕES DO PRODUTO PARA O MODAL DOS CARDS
# ============================================================


@bp.get('/produto/<int:produto_id>/opcoes-json')
def produto_opcoes_json(produto_id):

    c = db()

    try:
        produto = c.execute("""
            SELECT id_produto, nome_produto, preco
            FROM produtos
            WHERE id_produto = ?
              AND ativo = 1
        """, (produto_id,)).fetchone()

        if not produto:
            return jsonify({
                "sucesso": False,
                "mensagem": "Produto não encontrado ou indisponível."
            }), 404

        grupos_db = c.execute("""
            SELECT id, nome, tipo, obrigatorio, quantidade_maxima
            FROM grupos_opcoes
            WHERE produto_id = ?
              AND ativo = 1
            ORDER BY id
        """, (produto_id,)).fetchall()

        grupos = []

        for grupo in grupos_db:

            opcoes_db = c.execute("""
                SELECT id, nome, preco
                FROM opcoes_produto
                WHERE grupo_id = ?
                  AND ativo = 1
                ORDER BY id
            """, (grupo["id"],)).fetchall()

            grupos.append({
                "id": grupo["id"],
                "nome": grupo["nome"],
                "tipo": grupo["tipo"],
                "obrigatorio": bool(grupo["obrigatorio"]),
                "quantidade_maxima": grupo["quantidade_maxima"],
                "opcoes": [
                    {
                        "id": opcao["id"],
                        "nome": opcao["nome"],
                        "preco": float(opcao["preco"])
                    }
                    for opcao in opcoes_db
                ]
            })

        return jsonify({
            "sucesso": True,
            "produto": {
                "id": produto["id_produto"],
                "nome": produto["nome_produto"],
                "preco": float(produto["preco"])
            },
            "grupos": grupos
        })

    finally:
        c.close()
