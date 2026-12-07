#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
INF1771 - Trabalho Final: Desafio dos Drones
Agente autonomo que combina:
  * Maquina de estados (EXPLORAR / COMBATE / PROCURAR_INIMIGO / COLETAR)
  * Logica proposicional simples (inferencia de pocos e teletransportes)
  * Busca informada (Dijkstra/A* sobre estados (x, y, direcao))

Uso:
    python agente.py --host atari.icad.puc-rio.br --port 8888 --name MeuAgente
"""
import argparse
import heapq
import queue
import random
import re
import socket
import threading
import time

W, H = 59, 34
DIRS = ["north", "east", "south", "west"]          # sentido horario
DEFAULT_VEC = {"north": (0, -1), "east": (1, 0), "south": (0, 1), "west": (-1, 0)}


# --------------------------------------------------------------------------
# Comunicacao (protocolo texto, ';' como separador). Se preferir, troque esta
# classe pelo wrapper do devkit: so precisa de send(cmd) e call(cmd).
# --------------------------------------------------------------------------
class Conn:
    def __init__(self, host, port, first_wait=0.6, idle=0.03):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.sock.settimeout(1.0)
        self.q = queue.Queue()
        self.first_wait, self.idle = first_wait, idle
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        buf = b""
        while self.alive:
            try:
                data = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not data:
                break
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.decode(errors="ignore").strip()
                if line:
                    self.q.put(line)
        self.alive = False

    def send(self, cmd):
        self.sock.sendall((cmd + "\n").encode())

    def call(self, cmd):
        """Envia e junta todas as linhas que chegarem (inclui avisos assincronos)."""
        self.send(cmd)
        lines, wait = [], self.first_wait
        while True:
            try:
                lines.append(self.q.get(timeout=wait))
            except queue.Empty:
                break
            wait = self.idle
        return lines


# --------------------------------------------------------------------------
# Parsing das respostas
# --------------------------------------------------------------------------
class Obs:
    def __init__(self):
        self.blocked = self.steps = self.breeze = self.flash = False
        self.blue = self.red = self.green = self.weak = False
        self.damage = self.hit = False
        self.enemy = None            # distancia (em passos) do inimigo a frente

    @property
    def item(self):
        return self.blue or self.red or self.weak

    def __str__(self):
        names = [n for n in ("blocked", "steps", "breeze", "flash", "blue", "red",
                             "weak", "damage", "hit") if getattr(self, n)]
        if self.enemy is not None:
            names.append("enemy#%d" % self.enemy)
        return ",".join(names) or "-"


def parse_obs(lines):
    o = Obs()
    for line in lines:
        for tok in re.split(r"[;,\s]+", line.lower()):
            m = re.match(r"ene\w*#(\d+)", tok)
            if m:
                o.enemy = int(m.group(1))
            elif tok == "blocked":
                o.blocked = True
            elif tok.startswith("steps"):
                o.steps = True
            elif tok == "breeze":
                o.breeze = True
            elif tok == "flash":
                o.flash = True
            elif tok == "bluelight":
                o.blue = True
            elif tok == "redlight":
                o.red = True
            elif tok == "greenlight":
                o.green = True
            elif tok == "weaklight":
                o.weak = True
            elif tok == "damage":
                o.damage = True
            elif tok == "hit":
                o.hit = True
    return o


def parse_status(lines):
    """Espera algo como  status;x;y;direcao;estado;pontos;energia"""
    for line in lines:
        if "#" in line:
            continue
        toks = [t.strip() for t in re.split(r"[;,]", line)]
        ints = [int(t) for t in toks if re.fullmatch(r"-?\d+", t)]
        if len(ints) >= 4:
            d = None
            for t in toks:
                for name in DIRS:
                    if name in t.lower():
                        d = name
            return {"x": ints[0], "y": ints[1], "dir": d, "score": ints[2], "energy": ints[3]}
    return None


# --------------------------------------------------------------------------
# Base de conhecimento + inferencia logica
# --------------------------------------------------------------------------
class Knowledge:
    def __init__(self):
        self.reset()

    def reset(self):
        self.visited = set()
        self.blocked = set()            # obstaculos (bateu e nao andou)
        self.pit_free = set()           # celulas provadamente sem poco
        self.tele_free = set()          # celulas provadamente sem teletransporte
        self.breeze, self.flash = set(), set()
        self.pit, self.tele = set(), set()   # confirmados
        self.looted = {}
        self.vec = dict(DEFAULT_VEC)

    @staticmethod
    def inb(c):
        return 0 <= c[0] < W and 0 <= c[1] < H

    def nbrs(self, c):
        x, y = c
        return [n for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)) if self.inb(n)]

    def update_cell(self, c, o):
        """Regras:  sem brisa em c  =>  vizinhos sem poco.
                    sem flash em c  =>  vizinhos sem teletransporte."""
        self.visited.add(c)
        self.pit_free.add(c)
        self.tele_free.add(c)
        if o.breeze:
            self.breeze.add(c)
        else:
            self.pit_free.update(self.nbrs(c))
        if o.flash:
            self.flash.add(c)
        else:
            self.tele_free.update(self.nbrs(c))
        self.infer()

    def infer(self):
        """Se uma celula com brisa tem so UM vizinho nao provado livre => ali ha poco."""
        for b in self.breeze:
            ns = self.nbrs(b)
            if any(n in self.blocked for n in ns):
                continue                # brisa pode vir do obstaculo: ambiguo
            cand = [n for n in ns if n not in self.pit_free]
            if len(cand) == 1:
                self.pit.add(cand[0])
        for f in self.flash:
            cand = [n for n in self.nbrs(f) if n not in self.tele_free]
            if len(cand) == 1:
                self.tele.add(cand[0])

    # ---- predicados de seguranca
    def passable(self, c):
        return self.inb(c) and c not in self.blocked and c not in self.pit and c not in self.tele

    def safe(self, c):
        return self.passable(c) and c in self.pit_free and c in self.tele_free

    def pit_risk(self, c):
        return sum(1 for n in self.nbrs(c) if n in self.breeze)

    # ---- busca
    def plan(self, start, dname, allowed, goal):
        """Dijkstra sobre (x, y, direcao). Acoes: w, s (re), a, d. Retorna lista de acoes."""
        di0 = DIRS.index(dname)
        s0 = (start[0], start[1], di0)
        pq, cnt = [(0.0, 0, s0)], 0
        best, prev = {s0: 0.0}, {}
        while pq:
            cost, _, s = heapq.heappop(pq)
            if cost > best.get(s, 1e9):
                continue
            x, y, di = s
            if (x, y) != start and goal((x, y)):
                acts = []
                while s in prev:
                    s, a = prev[s]
                    acts.append(a)
                return acts[::-1]
            vx, vy = self.vec[DIRS[di]]
            for a, ns, c in (("w", (x + vx, y + vy, di), 1.0),
                             ("s", (x - vx, y - vy, di), 1.05),
                             ("a", (x, y, (di - 1) % 4), 1.0),
                             ("d", (x, y, (di + 1) % 4), 1.0)):
                if (ns[0], ns[1]) != (x, y) and not allowed((ns[0], ns[1])):
                    continue
                nc = cost + c
                if nc < best.get(ns, 1e9):
                    best[ns] = nc
                    prev[ns] = (s, a)
                    cnt += 1
                    heapq.heappush(pq, (nc, cnt, ns))
        return None

    def choose_plan(self, pos, dname):
        # 1) fronteira 100% segura
        p = self.plan(pos, dname, self.safe, lambda c: c not in self.visited)
        if p:
            return p, "EXPLORAR"
        # 2) aceita risco de teletransporte (nao fatal, e ainda leva a lugar novo)
        p = self.plan(pos, dname, lambda c: self.passable(c) and c in self.pit_free,
                      lambda c: c not in self.visited)
        if p:
            return p, "EXPLORAR(risco-flash)"
        # 3) unico risco fatal: poco. Escolhe a celula com menor risco
        cands = [c for c in {n for v in self.visited for n in self.nbrs(v)}
                 if self.passable(c) and c not in self.visited and c not in self.pit_free]
        cands.sort(key=lambda c: (self.pit_risk(c), random.random()))
        for c in cands[:6]:
            p = self.plan(pos, dname, lambda q, c=c: self.safe(q) or q == c, lambda q, c=c: q == c)
            if p:
                return p, "ARRISCAR(risco=%d)" % self.pit_risk(c)
        # 4) tudo explorado: patrulha ate uma celula visitada aleatoria (acha inimigos)
        vis = [c for c in self.visited if c != pos and self.safe(c)]
        if vis:
            t = random.choice(vis)
            p = self.plan(pos, dname, self.safe, lambda q, t=t: q == t)
            if p:
                return p, "PATRULHAR"
        return None, "SEM-PLANO"


# --------------------------------------------------------------------------
# Agente (maquina de estados)
# --------------------------------------------------------------------------
class Agent:
    def __init__(self, conn, name, verbose=True):
        self.c, self.name, self.verbose = conn, name, verbose
        self.k = Knowledge()
        self.in_match = False
        self.reset_runtime()

    def reset_runtime(self):
        self.k.reset()
        self.last_act = None
        self.prev_pos = None
        self.prev_dir = "north"
        self.dir_est = "north"
        self.scan_left = 0
        self.scan_cd = 0
        self.nohit = 0
        self.shoot_block = 0
        self.dmg_recent = 0
        self.step_n = 0

    def log(self, *a):
        if self.verbose:
            print(*a, flush=True)

    # ---- servidor
    def game_state(self):
        txt = " ".join(self.c.call("g")).lower()
        if "gameover" in txt or "game over" in txt:
            return "gameover"
        if "ready" in txt:
            return "ready"
        if "game" in txt:
            return "game"
        return "unknown"

    def act(self, a):
        self.last_act = a
        self.c.send(a)
        if a == "d":
            self.dir_est = DIRS[(DIRS.index(self.dir_est) + 1) % 4]
        elif a == "a":
            self.dir_est = DIRS[(DIRS.index(self.dir_est) - 1) % 4]

    # ---- um passo de decisao
    def step(self):
        k = self.k
        o = parse_obs(self.c.call("o"))
        st = parse_status(self.c.call("q"))
        if st is None:
            return False
        pos = (st["x"], st["y"])
        dname = st["dir"] or self.dir_est
        self.dir_est = dname
        self.step_n += 1

        # --- consequencia da ultima acao de movimento
        if self.last_act in ("w", "s") and self.prev_pos is not None:
            dx, dy = pos[0] - self.prev_pos[0], pos[1] - self.prev_pos[1]
            sign = 1 if self.last_act == "w" else -1
            if abs(dx) + abs(dy) == 1:                       # andou 1: calibra vetor
                v = (dx * sign, dy * sign)
                k.vec[self.prev_dir] = v
                k.vec[DIRS[(DIRS.index(self.prev_dir) + 2) % 4]] = (-v[0], -v[1])
            elif abs(dx) + abs(dy) > 1:                      # teletransporte!
                vx, vy = k.vec[self.prev_dir]
                tgt = (self.prev_pos[0] + vx * sign, self.prev_pos[1] + vy * sign)
                k.tele.add(tgt)
                self.log("   >> teletransportado; celula %s marcada como teleporte" % (tgt,))
            elif (dx, dy) == (0, 0) and o.blocked:           # nao andou
                vx, vy = k.vec[self.prev_dir]
                tgt = (self.prev_pos[0] + vx * sign, self.prev_pos[1] + vy * sign)
                if k.inb(tgt):
                    k.blocked.add(tgt)

        k.update_cell(pos, o)
        if o.damage:
            self.dmg_recent = 3
        elif self.dmg_recent:
            self.dmg_recent -= 1
        if o.hit:
            self.nohit = 0
        if self.scan_cd:
            self.scan_cd -= 1
        if self.shoot_block:
            self.shoot_block -= 1

        # ---------------- decisao ----------------
        state, action = None, None
        enemy_close = o.enemy is not None and o.enemy <= 3

        if o.enemy is not None and self.shoot_block == 0 and (
                not o.item or enemy_close or self.dmg_recent):
            state, action = "COMBATE", "e"
            self.nohit += 1
            if self.nohit >= 12:                  # atirando no vazio: pausa
                self.shoot_block, self.nohit = 10, 0
        elif o.item and k.looted.get(pos, 0) < 2:
            state, action = "COLETAR", "t"
            k.looted[pos] = k.looted.get(pos, 0) + 1
        else:
            if o.damage and o.enemy is None and self.scan_left == 0:
                self.scan_left = 3
            elif o.steps and self.scan_cd == 0 and self.scan_left == 0:
                self.scan_left, self.scan_cd = 3, 10
            if self.scan_left and o.enemy is None:
                state, action = "PROCURAR_INIMIGO", "d"
                self.scan_left -= 1
            else:
                plan, label = k.choose_plan(pos, dname)
                if plan:
                    state, action = label, plan[0]
                else:
                    state, action = "SEM-PLANO", random.choice("wad")

        self.log("[%4d] pos=%-8s dir=%-5s E=%-4s pts=%-6s obs=%-22s -> %-18s %s" % (
            self.step_n, pos, dname[0].upper(), st["energy"], st["score"], o, state, action))
        self.prev_pos, self.prev_dir = pos, dname
        self.act(action)
        return st["energy"] > 0

    # ---- laco principal
    def run(self, max_steps=None):
        self.c.send("name;" + self.name)
        fails = 0
        while self.c.alive:
            if not self.in_match or fails >= 2 or self.step_n % 25 == 0:
                gs = self.game_state()
                if gs in ("ready", "gameover"):
                    if self.in_match:
                        self.log("=== partida terminou (%s) ===" % gs)
                    self.in_match = False
                    fails = 0
                    time.sleep(1.0)
                    continue
                if gs == "game" and not self.in_match:
                    self.log("=== NOVA PARTIDA ===")
                    self.reset_runtime()
                    self.in_match = True
                elif gs == "unknown" and not self.in_match:
                    time.sleep(0.5)
                    continue
            ok = self.step()
            fails = 0 if ok else fails + 1
            if max_steps and self.step_n >= max_steps:
                break
        self.log("conexao encerrada")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="atari.icad.puc-rio.br")
    ap.add_argument("--port", type=int, default=8888)
    ap.add_argument("--name", default="AgenteIA")
    ap.add_argument("--max-steps", type=int, default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    conn = Conn(a.host, a.port)
    try:
        Agent(conn, a.name, not a.quiet).run(a.max_steps)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            conn.send("quit")
        except OSError:
            pass


if __name__ == "__main__":
    main()