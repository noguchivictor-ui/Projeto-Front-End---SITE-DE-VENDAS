
import re


# ============================================================
# CORES SALVAS NO BANCO DE DADOS
# ============================================================

CHAVES_COR = (
    "cor_tema",
    "cor_fundo",
    "cor_texto",
    "cor_texto_suave",
    "cor_borda",
    "cor_botao",
    "cor_botao_texto",
    "cor_sucesso",
    "cor_erro",
)


# ============================================================
# PALETAS SALTY - BAIXA SATURAÇÃO
# ============================================================

PALETAS = {
    "porcelana": {"nome":"Porcelana", "cor_tema":"#B9AAA0", "cor_fundo":"#F8F7F5", "cor_texto":"#393431", "cor_texto_suave":"#706963", "cor_borda":"#E5E0DC", "cor_botao":"#75665D", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#496B55", "cor_erro":"#985B55"},
    "areia": {"nome":"Areia", "cor_tema":"#C5AE91", "cor_fundo":"#F8F5EF", "cor_texto":"#40372F", "cor_texto_suave":"#74685C", "cor_borda":"#E7DED1", "cor_botao":"#80694F", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#4D6B50", "cor_erro":"#985B55"},
    "nevoa": {"nome":"Névoa", "cor_tema":"#AAB8BE", "cor_fundo":"#F5F7F8", "cor_texto":"#303A3F", "cor_texto_suave":"#65737A", "cor_borda":"#DCE4E7", "cor_botao":"#5E737C", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#496B55", "cor_erro":"#985B55"},
    "salvia": {"nome":"Sálvia", "cor_tema":"#AAB6A2", "cor_fundo":"#F5F7F2", "cor_texto":"#343B32", "cor_texto_suave":"#65705F", "cor_borda":"#DDE4D8", "cor_botao":"#65745D", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#45664D", "cor_erro":"#985B55"},
    "rose_quartzo": {"nome":"Rosé Quartzo", "cor_tema":"#C6A9A8", "cor_fundo":"#FAF6F5", "cor_texto":"#433635", "cor_texto_suave":"#796563", "cor_borda":"#EADDDC", "cor_botao":"#896B6B", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#496B55", "cor_erro":"#985B55"},
    "lavanda_cinza": {"nome":"Lavanda Cinza", "cor_tema":"#B3ACBF", "cor_fundo":"#F7F6F9", "cor_texto":"#393641", "cor_texto_suave":"#6D6878", "cor_borda":"#E3DFE9", "cor_botao":"#716A80", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#496B55", "cor_erro":"#985B55"},
    "champanhe": {"nome":"Champanhe", "cor_tema":"#C9B99A", "cor_fundo":"#FAF8F2", "cor_texto":"#403A30", "cor_texto_suave":"#746B5C", "cor_borda":"#E9E2D3", "cor_botao":"#817052", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#496B55", "cor_erro":"#985B55"},
    "mare": {"nome":"Maré", "cor_tema":"#A6BFBA", "cor_fundo":"#F3F8F7", "cor_texto":"#303D3B", "cor_texto_suave":"#5F7470", "cor_borda":"#D9E7E3", "cor_botao":"#55736D", "cor_botao_texto":"#FFFFFF", "cor_sucesso":"#45664D", "cor_erro":"#985B55"},
}


# ============================================================
# PALETA PADRÃO
# ============================================================

PALETA_PADRAO = "porcelana"


# ============================================================
# VALIDAÇÃO HEX
# ============================================================

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def hex_valido(valor):
    return bool(_HEX.fullmatch(str(valor or "").strip()))


# ============================================================
# OBTER PALETA
# ============================================================

def obter_paleta(nome=None):

    nome = str(nome or "").strip().lower()

    if nome not in PALETAS:
        nome = PALETA_PADRAO

    return dict(PALETAS[nome])


# ============================================================
# CONVERSÃO DE CORES
# ============================================================

def _rgb(hex_):

    h = hex_.lstrip("#")

    return tuple(
        int(h[i:i + 2], 16)
        for i in (0, 2, 4)
    )


def _luz(hex_):

    def canal(c):

        c /= 255

        if c <= 0.04045:
            return c / 12.92

        return ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (
        canal(c)
        for c in _rgb(hex_)
    )

    return (
        0.2126 * r +
        0.7152 * g +
        0.0722 * b
    )


# ============================================================
# CONTRASTE
# ============================================================

def contraste(a, b):

    la = _luz(a)
    lb = _luz(b)

    claro = max(la, lb)
    escuro = min(la, lb)

    return (claro + 0.05) / (escuro + 0.05)


# ============================================================
# MISTURA DE CORES
# ============================================================

def _mix(a, b, t):

    ra = _rgb(a)
    rb = _rgb(b)

    resultado = tuple(
        round(x + (y - x) * t)
        for x, y in zip(ra, rb)
    )

    return "#%02X%02X%02X" % resultado


# ============================================================
# MELHOR COR PARA TEXTO
# ============================================================

def _melhor_texto(fundo):

    branco = "#FFFFFF"
    escuro = "#242424"

    if contraste(fundo, branco) >= contraste(fundo, escuro):
        return branco

    return escuro


# ============================================================
# AJUSTE AUTOMÁTICO DE CONTRASTE
# ============================================================

def _garantir(cor, fundo, minimo):

    if contraste(cor, fundo) >= minimo:
        return cor

    alvo = (
        "#000000"
        if _luz(fundo) > 0.4
        else "#FFFFFF"
    )

    for passo in range(1, 101):

        nova = _mix(
            cor,
            alvo,
            passo / 100
        )

        if contraste(nova, fundo) >= minimo:
            return nova

    return alvo


# ============================================================
# TEXTO SECUNDÁRIO CLARO
# ============================================================

def _gerar_texto_secundario(cor_tema, fundo="#FFFFFF"):
    # Texto secundário deve continuar discreto, mas legível (mínimo WCAG AA).
    return _garantir(cor_tema, fundo, 4.5)


# ============================================================
# NORMALIZAÇÃO DAS CORES
# ============================================================

def normalizar(dados):

    if not hasattr(dados, "get"):
        dados = {}

    # --------------------------------------------------------
    # Identifica a paleta selecionada
    # --------------------------------------------------------

    nome_paleta = (
        dados.get("paleta")
        or dados.get("nome_paleta")
        or dados.get("tema_paleta")
        or PALETA_PADRAO
    )

    base = obter_paleta(nome_paleta)

    cores = {}

    # --------------------------------------------------------
    # Utiliza a paleta como base.
    # Cores personalizadas salvas no banco têm prioridade.
    # --------------------------------------------------------

    for chave in CHAVES_COR:

        valor = str(
            dados.get(chave, "") or ""
        ).strip()

        if hex_valido(valor):
            cores[chave] = valor.upper()
        else:
            cores[chave] = base[chave]

    avisos = []

    fundo = cores["cor_fundo"]

    # --------------------------------------------------------
    # TEXTO PRINCIPAL
    # --------------------------------------------------------

    original = cores["cor_texto"]

    cores["cor_texto"] = _garantir(
        original,
        fundo,
        7
    )

    if cores["cor_texto"] != original:
        avisos.append(
            "O texto principal foi ajustado para melhorar a leitura."
        )

    # --------------------------------------------------------
    # TEXTO SECUNDÁRIO: contraste mínimo 4.5:1
    # --------------------------------------------------------
    original_suave = cores["cor_texto_suave"]
    cores["cor_texto_suave"] = _garantir(
        original_suave,
        fundo,
        4.5
    )
    if cores["cor_texto_suave"] != original_suave:
        avisos.append(
            "O texto secundário foi escurecido automaticamente para manter a leitura."
        )

    # --------------------------------------------------------
    # TEXTO DOS BOTÕES
    # --------------------------------------------------------

    if contraste(
        cores["cor_botao_texto"],
        cores["cor_botao"]
    ) < 4.5:

        cores["cor_botao_texto"] = _melhor_texto(
            cores["cor_botao"]
        )

        avisos.append(
            "O texto dos botões foi ajustado automaticamente."
        )

    # --------------------------------------------------------
    # LINKS E DESTAQUES
    # --------------------------------------------------------

    cores["_destaque_texto"] = _garantir(
        cores["cor_tema"],
        fundo,
        4.5
    )

    # --------------------------------------------------------
    # BORDAS
    # --------------------------------------------------------

    if contraste(
        cores["cor_borda"],
        fundo
    ) < 1.15:

        alvo = (
            "#000000"
            if _luz(fundo) > 0.4
            else "#FFFFFF"
        )

        cores["cor_borda"] = _mix(
            fundo,
            alvo,
            0.12
        )

    return cores, avisos


# ============================================================
# GERAÇÃO DO CSS DINÂMICO
# ============================================================

def gerar_css(cores):

    cores, avisos = normalizar(cores)

    fundo = cores["cor_fundo"]
    tema = cores["cor_tema"]
    botao = cores["cor_botao"]

    # --------------------------------------------------------
    # SUPERFÍCIES
    # --------------------------------------------------------

    superficie = "#FFFFFF"

    superficie_suave = _mix(
        fundo,
        tema,
        0.06
    )

    # --------------------------------------------------------
    # HOVER DOS BOTÕES
    # --------------------------------------------------------

    hover = _mix(
        botao,
        "#000000",
        0.12
    )

    # --------------------------------------------------------
    # RODAPÉ
    # --------------------------------------------------------

    fundo_rodape = _mix(
        fundo,
        tema,
        0.16
    )

    texto_rodape = _garantir(
        cores["cor_texto"],
        fundo_rodape,
        7
    )

    texto_suave_rodape = _garantir(
        cores["cor_texto_suave"],
        fundo_rodape,
        4.5
    )

    # --------------------------------------------------------
    # CSS
    # --------------------------------------------------------

    return f"""
:root {{

    /* IDENTIDADE DA LOJA */

    --cor-loja: {tema};
    --cor-loja-texto: {cores['_destaque_texto']};
    --cor-loja-escuro: {hover};

    /* FUNDOS */

    --cor-fundo: {fundo};
    --superficie: {superficie};
    --superficie-suave: {superficie_suave};

    /* TEXTOS */

    --tinta: {cores['cor_texto']};
    --tinta-suave: {cores['cor_texto_suave']};

    /* BORDAS */

    --linha: {cores['cor_borda']};

    /* BOTÕES */

    --botao: {botao};
    --botao-hover: {hover};
    --botao-texto: {cores['cor_botao_texto']};

    /* ESTADOS */

    --ok: {cores['cor_sucesso']};
    --vermelho: {cores['cor_erro']};

    /* RODAPÉ */

    --fundo-rodape: {fundo_rodape};
    --texto-rodape: {texto_rodape};
    --texto-suave-rodape: {texto_suave_rodape};

}}
"""


# ============================================================
# TESTE DAS PALETAS
# ============================================================

if __name__ == "__main__":

    print("\nTESTANDO PALETAS SALTY\n")

    for nome, paleta in PALETAS.items():

        cores, avisos = normalizar(paleta)

        print(f"\n{paleta['nome']}")

        print(
            "Texto principal:",
            round(
                contraste(
                    cores["cor_texto"],
                    cores["cor_fundo"]
                ),
                2
            ),
            ":1"
        )

        print(
            "Texto secundário:",
            cores["cor_texto_suave"]
        )

        print(
            "Botão:",
            cores["cor_botao"]
        )

        print("Avisos:", avisos)

    print("\nTESTE CONCLUÍDO\n")
