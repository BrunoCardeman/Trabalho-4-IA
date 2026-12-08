import heapq
import threading
import time
from typing import List

from Map.Position import Position

LARGURA, ALTURA = 59, 34
DIRECOES = ["north", "east", "south", "west"]
PASSO = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}
COMANDO = {"w": "andar", "s": "andar_re", "a": "virar_esquerda", "d": "virar_direita"}

TEMPO_RENASCER = 120
DESVIO_TESOURO = 25
ENERGIA_BAIXA = 50
PEGAR_POWERUP = 90
MAX_ERROS = 6
PAUSA_TIRO = 8
ESPERA_GIRO = 12
INTERVALO_PARTIDA = 15.0


def distancia(a, b):
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


class Mapa:
    def __init__(self):
        self.visitados = set()
        self.paredes = set()
        self.ocupados = {}
        self.sem_poco = set()
        self.sem_tele = set()
        self.brisas = set()
        self.flashes = set()
        self.pocos = set()
        self.teles = set()
        self.itens = {}

    def dentro(self, c):
        return 0 <= c[0] < LARGURA and 0 <= c[1] < ALTURA

    def vizinhos(self, c):
        x, y = c
        return [v for v in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if self.dentro(v)]

    def atualizar(self, c, brisa, flash):
        self.visitados.add(c)
        self.sem_poco.add(c)
        self.sem_tele.add(c)
        if brisa:
            self.brisas.add(c)
        else:
            self.sem_poco.update(self.vizinhos(c))
        if flash:
            self.flashes.add(c)
        else:
            self.sem_tele.update(self.vizinhos(c))
        self.deduzir()

    def marcar_parede(self, c):
        if self.dentro(c):
            self.paredes.add(c)
            self.sem_poco.add(c)
            self.sem_tele.add(c)
            self.deduzir()

    def deduzir(self):
        for b in self.brisas:
            possiveis = [v for v in self.vizinhos(b) if v not in self.sem_poco]
            if len(possiveis) == 1:
                self.pocos.add(possiveis[0])
        for f in self.flashes:
            possiveis = [v for v in self.vizinhos(f) if v not in self.sem_tele]
            if len(possiveis) == 1:
                self.teles.add(possiveis[0])

    def livre(self, c, tick=0):
        if not self.dentro(c) or c in self.paredes or c in self.pocos or c in self.teles:
            return False
        return self.ocupados.get(c, -1) < tick

    def seguro(self, c, tick=0):
        return self.livre(c, tick) and c in self.sem_poco and c in self.sem_tele

    def risco(self, c):
        return sum(1 for v in self.vizinhos(c) if v in self.brisas)

    def caminho(self, inicio, direcao, pode_passar, objetivo, custo_max=1e9):
        d0 = DIRECOES.index(direcao)
        e0 = (inicio[0], inicio[1], d0)
        fila = [(0.0, 0, e0)]
        cont = 0
        melhor = {e0: 0.0}
        veio_de = {}
        while fila:
            custo, _, e = heapq.heappop(fila)
            if custo > melhor.get(e, 1e9) or custo > custo_max:
                continue
            x, y, d = e
            if (x, y) != inicio and objetivo((x, y)):
                acoes = []
                while e in veio_de:
                    e, a = veio_de[e]
                    acoes.append(a)
                return acoes[::-1], custo
            dx, dy = PASSO[DIRECOES[d]]
            for a, prox, c in (("w", (x + dx, y + dy, d), 1.0),
                               ("s", (x - dx, y - dy, d), 1.1),
                               ("a", (x, y, (d - 1) % 4), 1.0),
                               ("d", (x, y, (d + 1) % 4), 1.0)):
                if (prox[0], prox[1]) != (x, y) and not pode_passar((prox[0], prox[1])):
                    continue
                novo = custo + c
                if novo < melhor.get(prox, 1e9):
                    melhor[prox] = novo
                    veio_de[prox] = (e, a)
                    cont += 1
                    heapq.heappush(fila, (novo, cont, prox))
        return None, None


class GameAI():

    def __init__(self):
        self.lock = threading.RLock()
        self.player = Position(0, 0)
        self.state = "ready"
        self.dir = "north"
        self.score = 0
        self.energy = 0
        self.ultima_chamada = None
        self.NewGame()

    def NewGame(self):
        with self.lock:
            self.mapa = Mapa()
            self.tick = 0
            self.nova_obs = False
            self.obs = set()
            self.inimigo = None
            self.levou_tiro = False
            self.acertou = False
            self.ultima_acao = None
            self.pos_anterior = None
            self.dir_anterior = None
            self.giros = 0
            self.espera_giro = 0
            self.erros = 0
            self.pausa_tiro = 0
            self.dano_recente = 0
            self.tentativas = 0
            self.parado = 0
            self.inicio = time.time()

    def log(self, msg):
        print("[%6.1fs] %s" % (time.time() - self.inicio, msg), flush=True)

    def SetStatus(self, x: int, y: int, dir: str, state: str, score: int, energy: int):
        with self.lock:
            self.SetPlayerPosition(x, y)
            self.dir = dir.lower()
            self.state = state.lower()
            self.score = score
            self.energy = energy

    def GetCurrentObservableAdjacentPositions(self) -> List[Position]:
        return self.GetObservableAdjacentPositions(self.player)

    def GetObservableAdjacentPositions(self, pos):
        return [Position(pos.x - 1, pos.y), Position(pos.x + 1, pos.y),
                Position(pos.x, pos.y - 1), Position(pos.x, pos.y + 1)]

    def NextPositionAhead(self, steps):
        dx, dy = PASSO.get(self.dir, (0, 0))
        return Position(self.player.x + dx * steps, self.player.y + dy * steps)

    def NextPosition(self) -> Position:
        return self.NextPositionAhead(1)

    def GetPlayerPosition(self):
        return Position(self.player.x, self.player.y)

    def SetPlayerPosition(self, x: int, y: int):
        self.player.x = x
        self.player.y = y

    def GetObservations(self, o):
        with self.lock:
            o = [s.strip() for s in o if s and s.strip()]
            if o and all(s in ("hit", "damage") for s in o):
                for s in o:
                    if s == "hit":
                        self.acertou = True
                    else:
                        self.levou_tiro = True
                return
            self.obs = set()
            self.inimigo = None
            for s in o:
                if s.startswith("enemy#"):
                    try:
                        self.inimigo = int(s.replace("enemy#", ""))
                    except ValueError:
                        pass
                elif s == "hit":
                    self.acertou = True
                elif s == "damage":
                    self.levou_tiro = True
                else:
                    self.obs.add(s.lower())
            self.nova_obs = True

    def GetObservationsClean(self):
        with self.lock:
            self.obs = set()
            self.inimigo = None
            self.nova_obs = True

    def processar(self, pos):
        m = self.mapa
        if self.ultima_acao in ("w", "s") and self.pos_anterior is not None:
            sentido = 1 if self.ultima_acao == "w" else -1
            dx, dy = PASSO[self.dir_anterior]
            alvo = (self.pos_anterior[0] + dx * sentido, self.pos_anterior[1] + dy * sentido)
            andou = distancia(pos, self.pos_anterior)
            if andou > 1:
                m.teles.add(alvo)
                self.log("   >> teletransportado de %s, %s e teletransporte" % (self.pos_anterior, alvo))
            elif andou == 0 and "blocked" in self.obs:
                if "steps" in self.obs or self.inimigo == 1:
                    m.ocupados[alvo] = self.tick + 5
                else:
                    m.marcar_parede(alvo)

        m.atualizar(pos, "breeze" in self.obs, "flash" in self.obs)

        if "bluelight" in self.obs:
            m.itens.setdefault(pos, {"tipo": "blue", "pego": None})["pego"] = None
        elif "redlight" in self.obs:
            m.itens.setdefault(pos, {"tipo": "red", "pego": None})["pego"] = None
        elif pos in m.itens and m.itens[pos]["pego"] is None:
            m.itens[pos]["pego"] = self.tick

    def item_disponivel(self, c, tipo=None):
        item = self.mapa.itens.get(c)
        if item is None or (tipo and item["tipo"] != tipo):
            return False
        return item["pego"] is None or self.tick - item["pego"] >= TEMPO_RENASCER

    def ir(self, pos, objetivo, pode_passar=None, custo_max=1e9):
        if pode_passar is None:
            pode_passar = lambda c: self.mapa.seguro(c, self.tick)
        return self.mapa.caminho(pos, self.dir, pode_passar, objetivo, custo_max)

    def decidir(self, pos):
        m = self.mapa
        tem_tesouro = "bluelight" in self.obs
        tem_powerup = "redlight" in self.obs

        if self.inimigo is not None and self.pausa_tiro == 0:
            if not (tem_tesouro and self.inimigo > 3 and not self.dano_recente):
                self.erros += 1
                if self.erros >= MAX_ERROS:
                    self.pausa_tiro = PAUSA_TIRO
                    self.erros = 0
                return "COMBATE(enemy#%d)" % self.inimigo, "atacar"

        if (tem_tesouro or (tem_powerup and self.energy < PEGAR_POWERUP)) and self.tentativas < 2:
            self.tentativas += 1
            return ("COLETAR(tesouro)" if tem_tesouro else "COLETAR(powerup)"), "pegar_ouro"

        if self.levou_tiro and self.giros == 0 and self.energy > 25:
            self.giros = 3
        elif "steps" in self.obs and self.espera_giro == 0 and self.giros == 0:
            self.giros = 3
            self.espera_giro = ESPERA_GIRO
        if self.giros:
            self.giros -= 1
            return "PROCURAR_INIMIGO", "virar_direita"

        if self.energy < ENERGIA_BAIXA:
            p, _ = self.ir(pos, lambda c: c != pos and self.item_disponivel(c, "red"))
            if p:
                return "RECARREGAR", COMANDO[p[0]]

        p, _ = self.ir(pos, lambda c: c != pos and self.item_disponivel(c, "blue"),
                       custo_max=DESVIO_TESOURO)
        if p:
            return "TESOURO", COMANDO[p[0]]

        p, _ = self.ir(pos, lambda c: c not in m.visitados)
        if p:
            return "EXPLORAR", COMANDO[p[0]]

        p, _ = self.ir(pos, lambda c: c not in m.visitados,
                       pode_passar=lambda c: m.livre(c, self.tick) and c in m.sem_poco)
        if p:
            return "EXPLORAR(risco-flash)", COMANDO[p[0]]

        p, _ = self.ir(pos, lambda c: c != pos and self.item_disponivel(c))
        if p:
            return "REVISITAR", COMANDO[p[0]]

        self.parado += 1
        if m.itens:
            def falta(c):
                pego = m.itens[c]["pego"]
                return 0 if pego is None else max(0, TEMPO_RENASCER - (self.tick - pego))
            alvo = min(m.itens, key=lambda c: (falta(c), distancia(c, pos)))
            if alvo != pos:
                p, _ = self.ir(pos, lambda c: c == alvo)
                if p:
                    return "IR_PARA_ITEM", COMANDO[p[0]]

        if self.parado > 40 and len(m.visitados) < 15:
            opcoes = [c for c in {v for c in m.visitados for v in m.vizinhos(c)}
                      if m.livre(c, self.tick) and c not in m.visitados]
            opcoes.sort(key=lambda c: (m.risco(c), distancia(c, pos)))
            for c in opcoes[:5]:
                p, _ = self.ir(pos, lambda q, c=c: q == c,
                               pode_passar=lambda q, c=c: m.seguro(q, self.tick) or q == c)
                if p:
                    return "ARRISCAR(risco=%d)" % m.risco(c), COMANDO[p[0]]

        if self.parado % 6 == 0:
            return "VIGIAR", "virar_direita"
        return "AGUARDAR", ""

    def GetDecision(self) -> str:
        with self.lock:
            agora = time.time()
            if self.ultima_chamada and agora - self.ultima_chamada > INTERVALO_PARTIDA:
                self.log("=== nova partida, memoria zerada ===")
                self.NewGame()
            self.ultima_chamada = agora

            if self.state != "game" or not self.nova_obs:
                return ""
            self.nova_obs = False
            self.tick += 1
            pos = (self.player.x, self.player.y)

            self.processar(pos)
            if pos != self.pos_anterior:
                self.tentativas = 0
            if self.acertou:
                self.erros = 0
            self.dano_recente = 4 if self.levou_tiro else max(0, self.dano_recente - 1)
            self.espera_giro = max(0, self.espera_giro - 1)
            self.pausa_tiro = max(0, self.pausa_tiro - 1)

            estado, acao = self.decidir(pos)
            if estado not in ("AGUARDAR", "VIGIAR", "IR_PARA_ITEM") and not estado.startswith("ARRISCAR"):
                self.parado = 0

            percebeu = sorted(self.obs)
            if self.inimigo is not None:
                percebeu.append("enemy#%d" % self.inimigo)
            if self.levou_tiro:
                percebeu.append("DANO")
            if self.acertou:
                percebeu.append("ACERTO")
            self.log("#%-4d pos=(%2d,%2d) %-5s E=%-3d pts=%-6d obs=%-28s -> %-20s %s" % (
                self.tick, pos[0], pos[1], self.dir, self.energy, self.score,
                ",".join(percebeu) or "-", estado, acao))

            self.levou_tiro = False
            self.acertou = False
            self.pos_anterior = pos
            self.dir_anterior = self.dir
            self.ultima_acao = {v: k for k, v in COMANDO.items()}.get(acao)
            return acao
