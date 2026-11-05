"""
Gerador de QR Code em Python puro (sem bibliotecas externas).

Modo byte, correção de erros nível M, versões 1 a 20 (até 666 bytes),
mais do que suficiente para um código "Pix copia e cola".

Uso:
    from qrsvg import gerar_svg
    svg = gerar_svg("texto do QR")
"""

# Códigos de correção por bloco e quantidade de blocos (nível M), versões 1..20
_ECC_POR_BLOCO = (None, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26,
                  30, 22, 22, 24, 24, 28, 28, 26, 26, 26)
_NUM_BLOCOS = (None, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5,
               5, 8, 9, 9, 10, 10, 11, 13, 14, 16)

VERSAO_MAXIMA = 20


def _modulos_brutos(ver):
    resultado = (16 * ver + 128) * ver + 64
    if ver >= 2:
        n = ver // 7 + 2
        resultado -= (25 * n - 10) * n - 55
        if ver >= 7:
            resultado -= 36
    return resultado


def _bytes_de_dados(ver):
    return (
        _modulos_brutos(ver) // 8
        - _ECC_POR_BLOCO[ver] * _NUM_BLOCOS[ver]
    )


def _gf_mul(x, y):
    z = 0
    for i in reversed(range(8)):
        z = (z << 1) ^ ((z >> 7) * 0x11D)
        z ^= ((y >> i) & 1) * x
    return z


def _divisor_rs(grau):
    resultado = [0] * (grau - 1) + [1]
    raiz = 1
    for _ in range(grau):
        for j in range(grau):
            resultado[j] = _gf_mul(resultado[j], raiz)
            if j + 1 < grau:
                resultado[j] ^= resultado[j + 1]
        raiz = _gf_mul(raiz, 2)
    return resultado


def _resto_rs(dados, divisor):
    resultado = [0] * len(divisor)
    for b in dados:
        fator = b ^ resultado.pop(0)
        resultado.append(0)
        for i, coef in enumerate(divisor):
            resultado[i] ^= _gf_mul(coef, fator)
    return resultado


def _codificar(dados, ver):
    """Devolve os codewords finais (dados + correção, intercalados)."""
    capacidade = _bytes_de_dados(ver)
    bits = []

    def adicionar(valor, qtd):
        for i in reversed(range(qtd)):
            bits.append((valor >> i) & 1)

    adicionar(0b0100, 4)                       # modo byte
    adicionar(len(dados), 8 if ver <= 9 else 16)
    for b in dados:
        adicionar(b, 8)

    total_bits = capacidade * 8
    adicionar(0, min(4, total_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)

    codewords = [
        int("".join(map(str, bits[i:i + 8])), 2)
        for i in range(0, len(bits), 8)
    ]
    pad = 0xEC
    while len(codewords) < capacidade:
        codewords.append(pad)
        pad ^= 0xEC ^ 0x11

    n_blocos = _NUM_BLOCOS[ver]
    ecc_len = _ECC_POR_BLOCO[ver]
    brutos = _modulos_brutos(ver) // 8
    n_curtos = n_blocos - brutos % n_blocos
    tam_curto = brutos // n_blocos

    divisor = _divisor_rs(ecc_len)
    blocos = []
    k = 0
    for i in range(n_blocos):
        qtd = tam_curto - ecc_len + (0 if i < n_curtos else 1)
        parte = codewords[k:k + qtd]
        k += qtd
        ecc = _resto_rs(parte, divisor)
        if i < n_curtos:
            parte = parte + [0]          # alinha blocos curtos e longos
        blocos.append(parte + ecc)

    resultado = []
    for i in range(len(blocos[0])):
        for j, bloco in enumerate(blocos):
            if i != tam_curto - ecc_len or j >= n_curtos:
                resultado.append(bloco[i])
    return resultado


def _posicoes_alinhamento(ver):
    if ver == 1:
        return []
    n = ver // 7 + 2
    passo = (ver * 4 + n * 2 + 1) // (n * 2 - 2) * 2
    resultado = [ver * 4 + 10 - i * passo for i in range(n - 1)] + [6]
    return list(reversed(resultado))


def _bit(valor, i):
    return ((valor >> i) & 1) != 0


class _Matriz:
    def __init__(self, ver):
        self.ver = ver
        self.tam = ver * 4 + 17
        self.m = [[False] * self.tam for _ in range(self.tam)]
        self.f = [[False] * self.tam for _ in range(self.tam)]

    def definir(self, x, y, escuro):
        self.m[y][x] = escuro
        self.f[y][x] = True

    def padroes_de_funcao(self):
        t = self.tam
        for i in range(t):
            self.definir(6, i, i % 2 == 0)
            self.definir(i, 6, i % 2 == 0)

        for cx, cy in ((3, 3), (t - 4, 3), (3, t - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < t and 0 <= y < t:
                        self.definir(x, y, max(abs(dx), abs(dy)) not in (2, 4))

        pos = _posicoes_alinhamento(self.ver)
        n = len(pos)
        for i in range(n):
            for j in range(n):
                if (i == 0 and j == 0) or (i == 0 and j == n - 1) or (i == n - 1 and j == 0):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.definir(pos[i] + dx, pos[j] + dy,
                                     max(abs(dx), abs(dy)) != 1)

        self.formato(0)
        self.versao()

    def formato(self, mascara):
        t = self.tam
        dados = (0 << 3) | mascara          # nível M = 0
        resto = dados
        for _ in range(10):
            resto = (resto << 1) ^ ((resto >> 9) * 0x537)
        bits = ((dados << 10) | resto) ^ 0x5412

        for i in range(0, 6):
            self.definir(8, i, _bit(bits, i))
        self.definir(8, 7, _bit(bits, 6))
        self.definir(8, 8, _bit(bits, 7))
        self.definir(7, 8, _bit(bits, 8))
        for i in range(9, 15):
            self.definir(14 - i, 8, _bit(bits, i))
        for i in range(0, 8):
            self.definir(t - 1 - i, 8, _bit(bits, i))
        for i in range(8, 15):
            self.definir(8, t - 15 + i, _bit(bits, i))
        self.definir(8, t - 8, True)

    def versao(self):
        if self.ver < 7:
            return
        resto = self.ver
        for _ in range(12):
            resto = (resto << 1) ^ ((resto >> 11) * 0x1F25)
        bits = (self.ver << 12) | resto
        for i in range(18):
            b = _bit(bits, i)
            a = self.tam - 11 + i % 3
            c = i // 3
            self.definir(a, c, b)
            self.definir(c, a, b)

    def colocar_dados(self, dados):
        t = self.tam
        i = 0
        direita = t - 1
        while direita >= 1:
            if direita == 6:
                direita = 5
            for vert in range(t):
                for j in range(2):
                    x = direita - j
                    subindo = ((direita + 1) & 2) == 0
                    y = t - 1 - vert if subindo else vert
                    if not self.f[y][x] and i < len(dados) * 8:
                        self.m[y][x] = _bit(dados[i >> 3], 7 - (i & 7))
                        i += 1
            direita -= 2

    def mascarar(self, mascara):
        formulas = (
            lambda x, y: (x + y) % 2 == 0,
            lambda x, y: y % 2 == 0,
            lambda x, y: x % 3 == 0,
            lambda x, y: (x + y) % 3 == 0,
            lambda x, y: (x // 3 + y // 2) % 2 == 0,
            lambda x, y: x * y % 2 + x * y % 3 == 0,
            lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
        )
        f = formulas[mascara]
        for y in range(self.tam):
            for x in range(self.tam):
                if not self.f[y][x] and f(x, y):
                    self.m[y][x] = not self.m[y][x]

    def penalidade(self):
        t = self.tam
        m = self.m
        total = 0

        linhas = [m[y] for y in range(t)]
        colunas = [[m[y][x] for y in range(t)] for x in range(t)]
        padrao = [True, False, True, True, True, False, True,
                  False, False, False, False]

        for sequencia in linhas + colunas:
            corrida = 1
            for i in range(1, t):
                if sequencia[i] == sequencia[i - 1]:
                    corrida += 1
                else:
                    if corrida >= 5:
                        total += 3 + corrida - 5
                    corrida = 1
            if corrida >= 5:
                total += 3 + corrida - 5

            for i in range(t - 10):
                trecho = sequencia[i:i + 11]
                if trecho == padrao or trecho == padrao[::-1]:
                    total += 40

        for y in range(t - 1):
            for x in range(t - 1):
                if m[y][x] == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    total += 3

        escuros = sum(sum(1 for c in linha if c) for linha in m)
        k = -(-abs(escuros * 20 - t * t * 10) // (t * t)) - 1
        total += max(k, 0) * 10
        return total


def gerar_matriz(texto):
    """Devolve a matriz de módulos (lista de listas de bool)."""
    dados = texto.encode("utf-8")

    ver = None
    for v in range(1, VERSAO_MAXIMA + 1):
        cabecalho = 4 + (8 if v <= 9 else 16)
        if cabecalho + len(dados) * 8 <= _bytes_de_dados(v) * 8:
            ver = v
            break
    if ver is None:
        raise ValueError("Texto grande demais para o QR Code.")

    codewords = _codificar(dados, ver)

    melhor = None
    melhor_pontos = None
    for mascara in range(8):
        q = _Matriz(ver)
        q.padroes_de_funcao()
        q.colocar_dados(codewords)
        q.mascarar(mascara)
        q.formato(mascara)
        pontos = q.penalidade()
        if melhor_pontos is None or pontos < melhor_pontos:
            melhor, melhor_pontos = q, pontos

    return melhor.m


def gerar_svg(texto, borda=4, rotulo="QR Code"):
    """QR Code como SVG pronto para colocar no HTML."""
    m = gerar_matriz(texto)
    n = len(m)
    total = n + borda * 2

    partes = []
    for y, linha in enumerate(m):
        x = 0
        while x < n:
            if linha[x]:
                inicio = x
                while x < n and linha[x]:
                    x += 1
                partes.append(
                    f"M{inicio + borda},{y + borda}h{x - inicio}v1h-{x - inicio}z"
                )
            else:
                x += 1

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total}" '
        f'role="img" aria-label="{rotulo}" shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#fff"/>'
        f'<path d="{"".join(partes)}" fill="#000"/></svg>'
    )
