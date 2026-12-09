# INF1771 - Trabalho 4 - Desafio dos Drones

## Grupo

- Bruno Kubudi Cardeman- 2312924
- Felipe Vanzin - 2411194
- Henrique Maia - 2421288

-Nome do bot: PIKACHU

## O que a gente fez

Nosso bot mistura três coisas que vimos na matéria: um agente lógico para descobrir onde estão os poços e teletransportes, busca para achar caminhos, e uma máquina de estados para decidir o que fazer em cada momento.

Todo o nosso código está no `GameAI.py`. O resto (`Program.py`, `Bot.py`, `Socket/`, `Map/`, `dto/`) é o devkit do professor, sem nenhuma mudança.

### Agente lógico

O bot vai montando um mapa na memória enquanto anda (classe `Mapa`). Para cada casa ele guarda se já passou por ela, se é parede, se sentiu brisa ou flash, e se tem algum item.

A partir disso ele deduz onde é seguro pisar, mais ou menos como no Mundo de Wumpus:

- se não sentiu brisa numa casa, nenhum vizinho dela é poço;
- se não viu flash, nenhum vizinho é teletransporte;
- se sentiu brisa e só sobrou um vizinho que pode ser poço, então o poço está ali (o mesmo vale para o flash);
- se mandou andar e apareceu longe, caiu num teletransporte, e essa casa fica marcada;
- se recebeu `blocked` e não tinha inimigo por perto, a casa da frente é parede.

O bot só anda por casas que ele tem certeza que não têm poço nem teletransporte. Quando acaba o que dá para explorar com segurança, ele aceita passar por onde pode ter teletransporte, que não mata. Poço ele só arrisca se ficar preso num cantinho bem pequeno do mapa.

### Busca

Para ir de um lugar a outro a gente usa Dijkstra, mas considerando a posição e também a direção do drone, porque virar gasta uma ação igual a andar. Assim o caminho escolhido é o que gasta menos comandos, e não só o mais curto em casas. Ele também sabe andar de ré quando compensa.

### Máquina de estados

A cada rodada o bot olha as opções na ordem abaixo e faz a primeira que se aplica:

1. **COMBATE**: tem inimigo na mira, então atira. Se errar muitos tiros seguidos, dá uma pausa, porque cada tiro custa 10 pontos.
2. **COLETAR**: está em cima de um tesouro, ou de um powerup com a energia baixa.
3. **PROCURAR_INIMIGO**: levou tiro ou ouviu passos, então gira para tentar achar o inimigo.
4. **RECARREGAR**: energia abaixo de 50, então vai atrás de um powerup que já conhece.
5. **TESOURO**: tem um tesouro conhecido perto e ele já deve ter renascido.
6. **EXPLORAR**: vai para a casa segura mais próxima que ainda não visitou.
7. **REVISITAR**: volta nos itens que já conhece.
8. **AGUARDAR**: se não tem mais nada para fazer, vai para o item que vai renascer primeiro e fica esperando em cima dele, girando de vez em quando para ver se aparece alguém. Como cada ação custa 1 ponto, ficar parado sai mais barato do que andar à toa.

Os itens nascem de novo sempre no mesmo lugar, por isso vale a pena guardar onde estavam e voltar depois.

### Memória

O mapa começa do zero em toda partida e nada é salvo em arquivo. Entre uma partida e outra o servidor fica uns 60 segundos sem jogo, e nesse tempo o `Bot.py` não chama o `GetDecision()`. Então, se passar mais de 15 segundos sem chamada, o `GameAI` entende que começou outra partida e apaga tudo.

## Como rodar

Precisa do Python 3.11, porque os arquivos do devkit vêm compilados para essa versão.

```bash
python3.11 Program.py
```

Nome, cor e servidor ficam no começo do `Bot.py`.

Na tela aparece uma linha para cada decisão, com o tempo, a posição, a direção, a energia, os pontos, o que o bot sentiu, o estado e a ação:

```
[  12.3s] #57   pos=(12, 7) east  E=100 pts=-56    obs=breeze                       -> EXPLORAR             virar_esquerda
```
