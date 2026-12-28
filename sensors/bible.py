"""Serviço de Sabedoria Bíblica (66 livros — Almeida PT-BR online + tesouro offline curado e devocionais)."""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote

from core.router import normalize_text
from sensors.http_client import ResilientHttpClient


@dataclass(frozen=True)
class BiblePassage:
    reference: str
    translation: str
    text: str
    book_info: str = ""
    source: str = "bible-api.com (Almeida)"
    available: bool = True
    error: str | None = None


@dataclass(frozen=True)
class DailyDevotional:
    date_iso: str
    theme: str
    reference: str
    verse_text: str
    reflection: str
    daily_action: str
    short_prayer: str


# Cânon completo de 66 livros: (chave_norm, nome_pt, slug_api_en, aliases, resumo_contexto)
_CANON_BOOKS: tuple[tuple[str, str, str, tuple[str, ...], str], ...] = (
    ("genesis", "Gênesis", "Genesis", ("gn", "gen"), "AT • Pentateuco — Criação, queda, alianças e patriarcas."),
    ("exodo", "Êxodo", "Exodus", ("ex",), "AT • Pentateuco — Libertação do Egito, Páscoa e a Lei no Sinai."),
    ("levitico", "Levítico", "Leviticus", ("lv", "lev"), "AT • Pentateuco — Santidade, adoração e vida em aliança."),
    ("numeros", "Números", "Numbers", ("nm", "num"), "AT • Pentateuco — Jornada no deserto e fidelidade de Deus."),
    ("deuteronomio", "Deuteronômio", "Deuteronomy", ("dt", "deut"), "AT • Pentateuco — Renovação da aliança e amor a Deus."),
    ("josue", "Josué", "Joshua", ("js", "jos"), "AT • Histórico — Coragem, obediência e posse da promessa."),
    ("juizes", "Juízes", "Judges", ("jz", "jui"), "AT • Histórico — Ciclos de queda, clamor e livramento."),
    ("rute", "Rute", "Ruth", ("rt", "rut"), "AT • Histórico — Lealdade, redenção e providência divina."),
    ("1 samuel", "1 Samuel", "1 Samuel", ("1sm", "1 sam"), "AT • Histórico — Samuel, Saul e a unção de Davi."),
    ("2 samuel", "2 Samuel", "2 Samuel", ("2sm", "2 sam"), "AT • Histórico — Reinado de Davi e a aliança davídica."),
    ("1 reis", "1 Reis", "1 Kings", ("1rs", "1 re"), "AT • Histórico — Sabedoria de Salomão, templo e divisão do reino."),
    ("2 reis", "2 Reis", "2 Kings", ("2rs", "2 re"), "AT • Histórico — Elias, Eliseu e advertências proféticas."),
    ("1 cronicas", "1 Crônicas", "1 Chronicles", ("1cr",), "AT • Histórico — Genealogia e adoração sob Davi."),
    ("2 cronicas", "2 Crônicas", "2 Chronicles", ("2cr",), "AT • Histórico — Templo, avivamentos e fidelidade."),
    ("esdras", "Esdras", "Ezra", ("ed", "esd"), "AT • Histórico — Retorno do exílio e restauração da Palavra."),
    ("neemias", "Neemias", "Nehemiah", ("ne", "nee"), "AT • Histórico — Liderança servidora, oração e reconstrução."),
    ("ester", "Ester", "Esther", ("et", "est"), "AT • Histórico — Providência oculta e coragem no tempo certo."),
    ("jo", "Jó", "Job", ("job",), "AT • Poético — Sofrimento, soberania de Deus e perseverança."),
    ("salmos", "Salmos", "Psalms", ("sl", "salmo", "ps"), "AT • Poético — Orações, louvor, lamento e confiança em Deus."),
    ("proverbios", "Provérbios", "Proverbs", ("pv", "prov", "proverbio"), "AT • Sabedoria — Sabedoria prática para trabalho, caráter, fala e família."),
    ("eclesiastes", "Eclesiastes", "Ecclesiastes", ("ec", "ecl"), "AT • Sabedoria — Sentido da vida e temor a Deus."),
    ("cantares", "Cantares", "Song of Solomon", ("ct", "canticos"), "AT • Poético — Amor fiel e celebração da aliança."),
    ("isaias", "Isaías", "Isaiah", ("is", "isa"), "AT • Profeta Maior — Santidade, consolo e profecias messiânicas."),
    ("jeremias", "Jeremias", "Jeremiah", ("jr", "jer"), "AT • Profeta Maior — Fidelidade em tempos difíceis e nova aliança."),
    ("lamentacoes", "Lamentações", "Lamentations", ("lm", "lam"), "AT • Profeta Maior — Dor honesta e misericórdias que se renovam."),
    ("ezequiel", "Ezequiel", "Ezekiel", ("ez", "eze"), "AT • Profeta Maior — Glória de Deus e renovação de coração."),
    ("daniel", "Daniel", "Daniel", ("dn", "dan"), "AT • Profeta Maior — Integridade no trabalho/cultura e soberania divina."),
    ("oseias", "Oseias", "Hosea", ("os", "ose"), "AT • Profeta Menor — Amor fiel e restaurador de Deus."),
    ("joel", "Joel", "Joel", ("jl",), "AT • Profeta Menor — Arrependimento e derramamento do Espírito."),
    ("amos", "Amós", "Amos", ("am",), "AT • Profeta Menor — Justiça social e retidão verdadeira."),
    ("obadias", "Obadias", "Obadiah", ("ob",), "AT • Profeta Menor — Humildade diante de Deus."),
    ("jonas", "Jonas", "Jonah", ("jn",), "AT • Profeta Menor — Misericórdia divina sem fronteiras."),
    ("miqueias", "Miqueias", "Micah", ("mq", "miq"), "AT • Profeta Menor — Praticar justiça, amar misericórdia e andar humildemente."),
    ("naum", "Naum", "Nahum", ("na",), "AT • Profeta Menor — Refúgio no dia da angústia."),
    ("habacuque", "Habacuque", "Habakkuk", ("hc", "hab"), "AT • Profeta Menor — O justo viverá pela fé mesmo sem entender tudo."),
    ("sofonias", "Sofonias", "Zephaniah", ("sf", "sof"), "AT • Profeta Menor — Alegria de Deus sobre seu povo."),
    ("ageu", "Ageu", "Haggai", ("ag",), "AT • Profeta Menor — Prioridades corretas e coragem para agir."),
    ("zacarias", "Zacarias", "Zechariah", ("zc", "zac"), "AT • Profeta Menor — Não por força nem violência, mas pelo Espírito."),
    ("malaquias", "Malaquias", "Malachi", ("ml", "mal"), "AT • Profeta Menor — Fidelidade integral e esperança messiânica."),
    ("mateus", "Mateus", "Matthew", ("mt", "mat"), "NT • Evangelho — Jesus como Rei, Sermão do Monte e Grande Comissão."),
    ("marcos", "Marcos", "Mark", ("mc", "mar"), "NT • Evangelho — Jesus como Servo em ação e entrega."),
    ("lucas", "Lucas", "Luke", ("lc", "luc"), "NT • Evangelho — Compaixão, oração e graça para todos."),
    ("joao", "João", "John", ("jo", "joa"), "NT • Evangelho — Divindade de Cristo, vida eterna e amor."),
    ("atos", "Atos", "Acts", ("at", "atos dos apostolos"), "NT • Histórico — Espírito Santo, igreja primitiva e missão."),
    ("romanos", "Romanos", "Romans", ("rm", "rom"), "NT • Epístola — Graça, justificação pela fé e vida no Espírito."),
    ("1 corintios", "1 Coríntios", "1 Corinthians", ("1co", "1 cor"), "NT • Epístola — Unidade, dons espirituais e o hino do amor (cap. 13)."),
    ("2 corintios", "2 Coríntios", "2 Corinthians", ("2co", "2 cor"), "NT • Epístola — Consolo nas lutas e poder aperfeiçoado na fraqueza."),
    ("galatas", "Gálatas", "Galatians", ("gl", "gal"), "NT • Epístola — Liberdade em Cristo e o fruto do Espírito."),
    ("efesios", "Efésios", "Ephesians", ("ef", "efe"), "NT • Epístola — Identidade em Cristo, família e armadura espiritual."),
    ("filipenses", "Filipenses", "Philippians", ("fp", "fil"), "NT • Epístola — Alegria, paz contra ansiedade e contentamento."),
    ("colossenses", "Colossenses", "Colossians", ("cl", "col"), "NT • Epístola — Supremacia de Cristo e excelência no trabalho."),
    ("1 tessalonicenses", "1 Tessalonicenses", "1 Thessalonians", ("1ts", "1 tess"), "NT • Epístola — Santidade diária, gratidão e esperança."),
    ("2 tessalonicenses", "2 Tessalonicenses", "2 Thessalonians", ("2ts", "2 tess"), "NT • Epístola — Perseverança e diligência no trabalho."),
    ("1 timoteo", "1 Timóteo", "1 Timothy", ("1tm", "1 tim"), "NT • Epístola — Liderança íntegra e piedade prática."),
    ("2 timoteo", "2 Timóteo", "2 Timothy", ("2tm", "2 tim"), "NT • Epístola — Coragem, domínio próprio e fidelidade às Escrituras."),
    ("tito", "Tito", "Titus", ("tt",), "NT • Epístola — Boas obras e caráter exemplar."),
    ("filemom", "Filemom", "Philemon", ("fm", "flm"), "NT • Epístola — Perdão e reconciliação prática."),
    ("hebreus", "Hebreus", "Hebrews", ("hb", "heb"), "NT • Epístola — Supremacia de Cristo e perseverança na fé."),
    ("tiago", "Tiago", "James", ("tg", "tia"), "NT • Epístola — Sabedoria prática, domínio da língua e fé com obras."),
    ("1 pedro", "1 Pedro", "1 Peter", ("1pe", "1 ped"), "NT • Epístola — Esperança viva e firmeza nas provações."),
    ("2 pedro", "2 Pedro", "2 Peter", ("2pe", "2 ped"), "NT • Epístola — Crescimento na graça e no conhecimento."),
    ("1 joao", "1 João", "1 John", ("1jo",), "NT • Epístola — Comunhão na luz e amor verdadeiro."),
    ("2 joao", "2 João", "2 John", ("2jo",), "NT • Epístola — Andar na verdade e no amor."),
    ("3 joao", "3 João", "3 John", ("3jo",), "NT • Epístola — Hospitalidade e fidelidade."),
    ("judas", "Judas", "Jude", ("jd", "jud"), "NT • Epístola — Guardando a fé com misericórdia."),
    ("apocalipse", "Apocalipse", "Revelation", ("ap", "apoc"), "NT • Profético — Vitória final de Cristo e nova criação."),
)

# Passagens essenciais offline (Almeida) para resposta instantânea mesmo sem internet
_OFFLINE_PASSAGES: dict[str, tuple[str, str]] = {
    "joao 3:16": (
        "João 3:16",
        "Porque Deus amou o mundo de tal maneira que deu o seu Filho unigênito, para que todo aquele que nele crê não pereça, mas tenha a vida eterna.",
    ),
    "salmos 23:1": ("Salmos 23:1", "O Senhor é o meu pastor; nada me faltará."),
    "salmos 23": (
        "Salmos 23:1-6",
        "O Senhor é o meu pastor; nada me faltará. Deitar-me faz em verdes pastos, guia-me mansamente a águas tranquilas. Refrigera a minha alma; guia-me pelas veredas da justiça, por amor do seu nome. Ainda que eu andasse pelo vale da sombra da morte, não temeria mal algum, porque tu estás comigo; a tua vara e o teu cajado me consolam.",
    ),
    "proverbios 3:5-6": (
        "Provérbios 3:5-6",
        "Confia no Senhor de todo o teu coração, e não te estribes no teu próprio entendimento. Reconhece-o em todos os teus caminhos, e ele endireitará as tuas veredas.",
    ),
    "filipenses 4:6-7": (
        "Filipenses 4:6-7",
        "Não estejais inquietos por coisa alguma; antes, as vossas petições sejam em tudo conhecidas diante de Deus pela oração e súplicas, com ação de graças. E a paz de Deus, que excede todo o entendimento, guardará os vossos corações e os vossos sentimentos em Cristo Jesus.",
    ),
    "filipenses 4:13": ("Filipenses 4:13", "Posso todas as coisas naquele que me fortalece."),
    "romanos 8:28": (
        "Romanos 8:28",
        "E sabemos que todas as coisas contribuem juntamente para o bem daqueles que amam a Deus, daqueles que são chamados por seu decreto.",
    ),
    "isaias 41:10": (
        "Isaías 41:10",
        "Não temas, porque eu sou contigo; não te assombres, porque eu sou o teu Deus; eu te esforço, e te ajudo, e te sustento com a destra da minha justiça.",
    ),
    "josue 1:9": (
        "Josué 1:9",
        "Não to mandei eu? Esforça-te e tem bom ânimo; não pasmes, nem te espantes, porque o Senhor, teu Deus, é contigo, por onde quer que andares.",
    ),
    "tiago 1:5": (
        "Tiago 1:5",
        "E, se algum de vós tem falta de sabedoria, peça-a a Deus, que a todos dá liberalmente e não o lança em rosto; e ser-lhe-á dada.",
    ),
    "colossenses 3:23": (
        "Colossenses 3:23",
        "E tudo quanto fizerdes, fazei-o de todo o coração, como ao Senhor e não aos homens.",
    ),
    "salmos 91:1-2": (
        "Salmos 91:1-2",
        "Aquele que habita no esconderijo do Altíssimo, à sombra do Onipotente descansará. Direi do Senhor: Ele é o meu Deus, o meu refúgio, a minha fortaleza, e nele confiarei.",
    ),
    "mateus 6:33": (
        "Mateus 6:33",
        "Mas buscai primeiro o Reino de Deus, e a sua justiça, e todas essas coisas vos serão acrescentadas.",
    ),
    "2 timoteo 1:7": (
        "2 Timóteo 1:7",
        "Porque Deus não nos deu o espírito de temor, mas de fortaleza, e de amor, e de moderação.",
    ),
}

# Tesouro temático de mentoria espiritual & dia a dia
_THEMES_TREASURY: dict[str, dict[str, Any]] = {
    "ansiedade": {
        "title": "Paz contra a Ansiedade",
        "verses": [
            ("Filipenses 4:6-7", _OFFLINE_PASSAGES["filipenses 4:6-7"][1]),
            ("1 Pedro 5:7", "Lançando sobre ele toda a vossa ansiedade, porque ele tem cuidado de vós."),
            ("Mateus 6:34", "Não vos inquieteis, pois, pelo dia de amanhã, porque o dia de amanhã cuidará de si mesmo."),
        ],
        "reflection": "A ansiedade cresce quando tentamos carregar o amanhã com as forças de hoje. Troque a preocupação silenciosa por oração específica e foque no único passo fiel que cabe a este momento.",
        "action": "Anote as 3 preocupações que mais pesam agora, entregue-as em oração e execute apenas a primeira ação concreta sob seu controle.",
        "prayer": "Senhor, acalma minha mente, guarda meu coração com a Tua paz e dá-me clareza para viver um passo de cada vez. Amém.",
    },
    "medo": {
        "title": "Coragem e Firmeza",
        "verses": [
            ("Isaías 41:10", _OFFLINE_PASSAGES["isaias 41:10"][1]),
            ("2 Timóteo 1:7", _OFFLINE_PASSAGES["2 timoteo 1:7"][1]),
            ("Josué 1:9", _OFFLINE_PASSAGES["josue 1:9"][1]),
        ],
        "reflection": "Coragem bíblica não é ausência de temor, mas avançar sabendo que você não caminha sozinho.",
        "action": "Enfrente hoje a tarefa que você tem adiado por receio, dando o primeiro passo de 10 minutos.",
        "prayer": "Deus, renova minha coragem, substitui o medo por domínio próprio e acompanha cada decisão minha hoje. Amém.",
    },
    "sabedoria": {
        "title": "Sabedoria e Discernimento",
        "verses": [
            ("Tiago 1:5", _OFFLINE_PASSAGES["tiago 1:5"][1]),
            ("Provérbios 3:5-6", _OFFLINE_PASSAGES["proverbios 3:5-6"][1]),
            ("Provérbios 9:10", "O temor do Senhor é o princípio da sabedoria, e a ciência do Santo, a prudência."),
        ],
        "reflection": "Inteligência resolve problemas; sabedoria escolhe o que realmente vale a pena construir. Ouça antes de responder e alinhe suas escolhas a princípios eternos.",
        "action": "Antes da sua próxima decisão importante, pause 2 minutos, peça direção a Deus e avalie o impacto a longo prazo.",
        "prayer": "Senhor, concede-me sabedoria clara, discernimento para escolher o bem e humildade para aprender. Amém.",
    },
    "trabalho": {
        "title": "Excelência no Trabalho e Vocação",
        "verses": [
            ("Colossenses 3:23", _OFFLINE_PASSAGES["colossenses 3:23"][1]),
            ("Provérbios 16:3", "Confia ao Senhor as tuas obras, e teus pensamentos serão estabelecidos."),
            ("Provérbios 14:23", "Em todo trabalho há proveito, mas a palavra dos lábios só encaminha para a pobreza."),
        ],
        "reflection": "Seu trabalho diário é campo de serviço e caráter. Constância silenciosa com excelência honra a Deus mais do que pressa sem direção.",
        "action": "Defina o bloco de foco mais importante de hoje e entregue-o com capricho e sem distrações.",
        "prayer": "Pai, abençoa o trabalho das minhas mãos, dá-me foco, criatividade e integridade em tudo o que eu construir hoje. Amém.",
    },
    "decisao": {
        "title": "Clareza em Decisões Difíceis",
        "verses": [
            ("Provérbios 3:5-6", _OFFLINE_PASSAGES["proverbios 3:5-6"][1]),
            ("Salmos 32:8", "Instruir-te-ei e ensinar-te-ei o caminho que deves seguir; guiar-te-ei com os meus olhos."),
            ("Provérbios 15:22", "Onde não há conselho, os projetos saem vãos, mas, com a multidão de conselheiros, se confirmarão."),
        ],
        "reflection": "Decisões sábias passam por três filtros: paz diante de Deus, alinhamento ético/bíblico e conselho prudente.",
        "action": "Escreva prós, riscos e valores envolvidos; se houver pressa artificial, dê a si mesmo tempo para discernir.",
        "prayer": "Senhor, fecha as portas que não são para mim e ilumina com clareza o caminho em que devo andar. Amém.",
    },
    "disciplina": {
        "title": "Domínio Próprio e Constância",
        "verses": [
            ("1 Coríntios 9:27", "Antes, subjugo o meu corpo e o reduzo à servidão."),
            ("Provérbios 25:28", "Como a cidade derrubada, que não tem muros, assim é o homem que não pode conter o seu espírito."),
            ("Gálatas 6:9", "E não nos cansemos de fazer bem, porque a seu tempo ceifaremos, se não houvermos desfalecido."),
        ],
        "reflection": "Grandes resultados nascem de pequenos hábitos fiéis repetidos mesmo sem vontade. Proteja sua rotina como quem protege uma muralha.",
        "action": "Cumpra hoje um hábito-âncora (leitura, foco ou saúde) antes de abrir redes sociais.",
        "prayer": "Deus, fortalece minha disciplina e constância para que minhas atitudes honrem o propósito que me deste. Amém.",
    },
    "forca": {
        "title": "Força no Cansaço",
        "verses": [
            ("Isaías 40:31", "Mas os que esperam no Senhor renovarão as suas forças e subirão com asas como águias."),
            ("Filipenses 4:13", _OFFLINE_PASSAGES["filipenses 4:13"][1]),
            ("2 Coríntios 12:9", "A minha graça te basta, porque o meu poder se aperfeiçoa na fraqueza."),
        ],
        "reflection": "Reconhecer o limite não é derrota — é o ponto onde a graça sustenta o que o esforço sozinho não alcança.",
        "action": "Faça uma pausa real de descanso hoje (água, respiração e 5 minutos de silêncio) sem culpa.",
        "prayer": "Senhor, renova minhas forças físicas, mentais e espirituais; sustenta-me onde hoje estou cansado. Amém.",
    },
    "familia": {
        "title": "Amor e Harmonia na Família",
        "verses": [
            ("Colossenses 3:13-14", "Suportando-vos uns aos outros e perdoando-vos uns aos outros... E, sobre tudo isto, revesti-vos de caridade, que é o vínculo da perfeição."),
            ("Provérbios 15:1", "A resposta branda desvia o furor, mas a palavra dura suscita a ira."),
        ],
        "reflection": "Em casa, presença atenta e palavras mansas valem mais do que ter razão em discussões pequenas.",
        "action": "Reserve hoje um gesto concreto de carinho, escuta sem celular ou gratidão com alguém da sua família.",
        "prayer": "Senhor, protege minha casa, guarda nossas palavras com mansidão e fortalece nossos laços de amor. Amém.",
    },
    "perdao": {
        "title": "Perdão e Libertação Interior",
        "verses": [
            ("Efésios 4:32", "Antes, sede uns para com os outros benignos, misericordiosos, perdoando-vos uns aos outros, como também Deus vos perdoou em Cristo."),
            ("Mateus 6:14", "Porque, se perdoardes aos homens as suas ofensas, também vosso Pai celestial vos perdoará a vós."),
        ],
        "reflection": "Perdoar não é aprovar o erro nem apagar limites saudáveis, mas recusar que a amargura governe o seu futuro.",
        "action": "Entregue hoje a Deus uma mágoa antiga e escolha responder com paz em vez de ressentimento.",
        "prayer": "Pai, limpa meu coração de toda raiz de amargura e ajuda-me a perdoar com a mesma graça que recebi. Amém.",
    },
    "gratidao": {
        "title": "Coração Grato",
        "verses": [
            ("1 Tessalonicenses 5:18", "Em tudo dai graças, porque esta é a vontade de Deus em Cristo Jesus para convosco."),
            ("Salmos 103:2", "Bendize, ó minha alma, ao Senhor, e não te esqueças de nenhum de seus benefícios."),
        ],
        "reflection": "A gratidão muda o foco do que falta para a fidelidade de Deus no que já foi sustentado até aqui.",
        "action": "Nomeie agora 3 bênçãos simples deste dia e agradeça explicitamente por cada uma.",
        "prayer": "Obrigado, Senhor, pela vida, pelo sustento diário e pelo Teu cuidado fiel mesmo nos detalhes que quase não noto. Amém.",
    },
    "proposito": {
        "title": "Propósito e Chamado",
        "verses": [
            ("Jeremias 29:11", "Porque eu bem sei os pensamentos que tenho a vosso respeito, diz o Senhor; pensamentos de paz e não de mal, para vos dar o fim que esperais."),
            ("Efésios 2:10", "Porque somos feitura sua, criados em Cristo Jesus para as boas obras, as quais Deus preparou para que andássemos nelas."),
            ("Mateus 6:33", _OFFLINE_PASSAGES["mateus 6:33"][1]),
        ],
        "reflection": "Propósito não é apenas um grande destino distante, mas fidelidade no que está diante de você hoje para abençoar pessoas.",
        "action": "Pergunte-se hoje: 'Como meu talento pode servir alguém de forma prática nesta semana?'",
        "prayer": "Senhor, alinha meus planos à Tua vontade e usa meus talentos para fazer diferença verdadeira na vida das pessoas. Amém.",
    },
    "fe": {
        "title": "Fé e Confiança",
        "verses": [
            ("Hebreus 11:1", "Ora, a fé é o firme fundamento das coisas que se esperam e a prova das coisas que se não veem."),
            ("Romanos 8:28", _OFFLINE_PASSAGES["romanos 8:28"][1]),
        ],
        "reflection": "A fé madura não ignora a realidade — ela enxerga que a fidelidade de Deus é maior que o cenário atual.",
        "action": "Troque hoje uma frase de murmuração por uma declaração prática de confiança e ação.",
        "prayer": "Senhor, aumenta a minha fé e ensina-me a confiar no Teu tempo mesmo quando ainda não vejo o caminho inteiro. Amém.",
    },
    "paz": {
        "title": "Paz Interior",
        "verses": [
            ("João 14:27", "Deixo-vos a paz, a minha paz vos dou; não vo-la dou como o mundo a dá. Não se turbe o vosso coração, nem se atemorize."),
            ("Salmos 4:8", "Em paz também me deitarei e dormirei, porque só tu, Senhor, me fazes habitar em segurança."),
        ],
        "reflection": "A paz de Cristo não depende de um dia sem problemas, mas da certeza de quem está no barco com você.",
        "action": "Desligue ruídos por 10 minutos hoje e descanse sua mente na presença de Deus.",
        "prayer": "Jesus, derrama Tua paz sobre minha mente e minha casa hoje. Amém.",
    },
    "esperanca": {
        "title": "Esperança Viva",
        "verses": [
            ("Lamentações 3:22-23", "As misericórdias do Senhor são a causa de não sermos consumidos; porque as suas misericórdias não têm fim. Novas são cada manhã; grande é a tua fidelidade."),
            ("Romanos 15:13", "Ora, o Deus de esperança vos encha de todo o gozo e paz em crença."),
        ],
        "reflection": "Cada manhã traz misericórdia nova. O capítulo difícil de ontem não define o final da sua história.",
        "action": "Recomece hoje com leveza aquilo que ficou pelo caminho — fidelidade recomeça sempre.",
        "prayer": "Senhor, renova minha esperança hoje e lembra-me que Tuas misericórdias se renovam a cada manhã. Amém.",
    },
}

_THEME_SYNONYMS: dict[str, str] = {
    "ansioso": "ansiedade",
    "preocupacao": "ansiedade",
    "estresse": "ansiedade",
    "stress": "ansiedade",
    "nervoso": "ansiedade",
    "medroso": "medo",
    "coragem": "medo",
    "inseguranca": "medo",
    "sabio": "sabedoria",
    "discernimento": "sabedoria",
    "carreira": "trabalho",
    "emprego": "trabalho",
    "estudos": "trabalho",
    "produtividade": "trabalho",
    "foco": "disciplina",
    "habito": "disciplina",
    "procrastinacao": "disciplina",
    "constancia": "disciplina",
    "decisoes": "decisao",
    "escolha": "decisao",
    "duvida": "decisao",
    "cansado": "forca",
    "cansaco": "forca",
    "desanimo": "forca",
    "tristeza": "esperanca",
    "triste": "esperanca",
    "luto": "esperanca",
    "casamento": "familia",
    "filhos": "familia",
    "pais": "familia",
    "relacionamento": "familia",
    "magoa": "perdao",
    "raiva": "perdao",
    "agradecer": "gratidao",
    "grato": "gratidao",
    "sentido": "proposito",
    "chamado": "proposito",
    "confianca": "fe",
    "descanso": "paz",
    "calma": "paz",
}


# Traduções suportadas (v9.0): código -> (nome completo, provedor preferencial, código abibliadigital)
SUPPORTED_BIBLE_TRANSLATIONS: dict[str, tuple[str, str, str]] = {
    "almeida": ("João Ferreira de Almeida (PT-BR)", "bible_api", "ra"),
    "nvi": ("Nova Versão Internacional (NVI)", "abibliadigital", "nvi"),
    "ara": ("Almeida Revista e Atualizada (ARA)", "abibliadigital", "ra"),
    "acf": ("Almeida Corrigida Fiel (ACF)", "abibliadigital", "acf"),
    "ntlh": ("Nova Tradução na Linguagem de Hoje (NTLH)", "abibliadigital", "ntlh"),
    "kjv": ("King James Version (KJV - EN)", "bible_api", "kjv"),
}

# Mapa de slugs PT-BR usados pela API abibliadigital.com.br (66 livros)
_ABIBLIA_BOOK_SLUGS: dict[str, str] = {
    "genesis": "gn", "exodo": "ex", "levitico": "lv", "numeros": "nm", "deuteronomio": "dt",
    "josue": "js", "juizes": "jz", "rute": "rt", "1 samuel": "1sm", "2 samuel": "2sm",
    "1 reis": "1rs", "2 reis": "2rs", "1 cronicas": "1cr", "2 cronicas": "2cr",
    "esdras": "ed", "neemias": "ne", "ester": "et", "jo": "job", "salmos": "sl",
    "proverbios": "pv", "eclesiastes": "ec", "cantares": "ct", "isaias": "is",
    "jeremias": "jr", "lamentacoes": "lm", "ezequiel": "ez", "daniel": "dn", "oseias": "os",
    "joel": "jl", "amos": "am", "obadias": "ob", "jonas": "jn", "miqueias": "mq",
    "naum": "na", "habacuque": "hc", "sofonias": "sf", "ageu": "ag", "zacarias": "zc",
    "malaquias": "ml", "mateus": "mt", "marcos": "mc", "lucas": "lc", "joao": "jo",
    "atos": "at", "romanos": "rm", "1 corintios": "1co", "2 corintios": "2co",
    "galatas": "gl", "efesios": "ef", "filipenses": "fp", "colossenses": "cl",
    "1 tessalonicenses": "1ts", "2 tessalonicenses": "2ts", "1 timoteo": "1tm",
    "2 timoteo": "2tm", "tito": "tt", "filemom": "fm", "hebreus": "hb", "tiago": "tg",
    "1 pedro": "1pe", "2 pedro": "2pe", "1 joao": "1jo", "2 joao": "2jo", "3 joao": "3jo",
    "judas": "jd", "apocalipse": "ap",
}

# Acervo offline multi-tradução para passagens-chave (resposta instantânea mesmo sem internet)
_MULTI_VERSION_OFFLINE: dict[str, dict[str, str]] = {
    "mateus 12:10": {
        "almeida": "E estava ali um homem que tinha uma das mãos mirrada; e eles, para o acusarem, o interrogaram, dizendo: É lícito curar nos sábados?",
        "nvi": "Estava ali um homem com uma das mãos atrofiada. Procurando um motivo para acusar Jesus, eles lhe perguntaram: É permitido curar no sábado?",
        "ara": "Achava-se ali um homem que tinha uma das mãos ressequida; e eles, então, com o intuito de acusá-lo, perguntaram a Jesus: É lícito curar no sábado?",
        "acf": "E estava ali um homem que tinha uma das mãos mirrada; e eles, para o acusarem, o interrogaram, dizendo: É lícito curar nos sábados?",
        "ntlh": "Estava ali um homem que tinha uma das mãos aleijada. Querendo encontrar algum motivo para acusar Jesus, algumas pessoas lhe perguntaram: A nossa Lei permite curar no sábado?",
        "kjv": "And, behold, there was a man which had his hand withered. And they asked him, saying, Is it lawful to heal on the sabbath days? that they might accuse him.",
    },
    "joao 3:16": {
        "almeida": "Porque Deus amou o mundo de tal maneira que deu o seu Filho unigênito, para que todo aquele que nele crê não pereça, mas tenha a vida eterna.",
        "nvi": "Porque Deus tanto amou o mundo que deu o seu Filho Unigênito, para que todo o que nele crer não pereça, mas tenha a vida eterna.",
        "ara": "Porque Deus amou ao mundo de tal maneira que deu o seu Filho unigênito, para que todo o que nele crê não pereça, mas tenha a vida eterna.",
        "acf": "Porque Deus amou o mundo de tal maneira que deu o seu Filho unigênito, para que todo aquele que nele crê não pereça, mas tenha a vida eterna.",
        "ntlh": "Porque Deus amou o mundo tanto, que deu o seu único Filho, para que todo aquele que nele crer não morra, mas tenha a vida eterna.",
        "kjv": "For God so loved the world, that he gave his only begotten Son, that whosoever believeth in him should not perish, but have everlasting life.",
    },
    "genesis 1:1": {
        "almeida": "No princípio, criou Deus os céus e a terra.",
        "nvi": "No princípio Deus criou os céus e a terra.",
        "ara": "No princípio criou Deus os céus e a terra.",
        "acf": "No princípio criou Deus os céus e a terra.",
        "ntlh": "No começo Deus criou os céus e a terra.",
        "kjv": "In the beginning God created the heaven and the earth.",
    },
    "salmos 23:1": {
        "almeida": "O Senhor é o meu pastor; nada me faltará.",
        "nvi": "O Senhor é o meu pastor; de nada terei falta.",
        "ara": "O Senhor é o meu pastor; nada me faltará.",
        "acf": "O Senhor é o meu pastor, nada me faltará.",
        "ntlh": "O Senhor é o meu pastor; nada me falta.",
        "kjv": "The LORD is my shepherd; I shall not want.",
    },
    "proverbios 3:5-6": {
        "almeida": "Confia no Senhor de todo o teu coração, e não te estribes no teu próprio entendimento. Reconhece-o em todos os teus caminhos, e ele endireitará as tuas veredas.",
        "nvi": "Confie no Senhor de todo o seu coração e não se apoie em seu próprio entendimento; reconheça o Senhor em todos os seus caminhos, e ele endireitará as suas veredas.",
        "ara": "Confia no Senhor de todo o teu coração e não te estribes no teu próprio entendimento. Reconhece-o em todos os teus caminhos, e ele endireitará as tuas veredas.",
        "acf": "Confia no Senhor de todo o teu coração, e não te estribes no teu próprio entendimento. Reconhece-o em todos os teus caminhos, e ele endireitará as tuas veredas.",
        "ntlh": "Confie no Senhor de todo o coração e não se apoie na sua própria inteligência. Lembre de Deus em tudo o que fizer, e ele lhe mostrará o caminho certo.",
        "kjv": "Trust in the LORD with all thine heart; and lean not unto thine own understanding. In all thy ways acknowledge him, and he shall direct thy paths.",
    },
    "romanos 8:28": {
        "almeida": "E sabemos que todas as coisas contribuem juntamente para o bem daqueles que amam a Deus, daqueles que são chamados por seu decreto.",
        "nvi": "Sabemos que Deus age em todas as coisas para o bem daqueles que o amam, dos que foram chamados de acordo com o seu propósito.",
        "ara": "Sabemos que todas as coisas cooperam para o bem daqueles que amam a Deus, daqueles que são chamados segundo o seu propósito.",
        "ntlh": "Pois sabemos que todas as coisas trabalham juntas para o bem daqueles que amam a Deus, daqueles a quem ele chamou de acordo com o seu plano.",
        "kjv": "And we know that all things work together for good to them that love God, to them who are the called according to his purpose.",
    },
    "filipenses 4:6-7": {
        "almeida": "Não estejais inquietos por coisa alguma; antes, as vossas petições sejam em tudo conhecidas diante de Deus pela oração e súplicas, com ação de graças. E a paz de Deus, que excede todo o entendimento, guardará os vossos corações e os vossos sentimentos em Cristo Jesus.",
        "nvi": "Não andem ansiosos por coisa alguma, mas em tudo, pela oração e súplicas, e com ação de graças, apresentem seus pedidos a Deus. E a paz de Deus, que excede todo o entendimento, guardará o coração e a mente de vocês em Cristo Jesus.",
        "ntlh": "Não se preocupem com nada, mas em todas as orações peçam a Deus o que vocês precisam e orem sempre com o coração agradecido. E a paz de Deus, que ninguém consegue entender, guardará o coração e a mente de vocês, pois vocês estão unidos com Cristo Jesus.",
        "kjv": "Be careful for nothing; but in every thing by prayer and supplication with thanksgiving let your requests be made known unto God. And the peace of God, which passeth all understanding, shall keep your hearts and minds through Christ Jesus.",
    },
}

# Referências cruzadas temáticas e exegéticas (AT <-> NT)
_CROSS_REFERENCES: dict[str, list[tuple[str, str]]] = {
    "genesis 1:1": [
        ("João 1:1-3", "O Verbo estava no princípio com Deus e tudo foi criado por meio dele."),
        ("Colossenses 1:16-17", "Todas as coisas foram criadas por Cristo e para Ele, e Nele tudo subsiste."),
        ("Hebreus 11:3", "Pela fé entendemos que o universo foi formado pela palavra de Deus."),
        ("Salmos 33:6", "Pela palavra do Senhor foram feitos os céus."),
    ],
    "mateus 12:10": [
        ("Mateus 12:11-12", "Jesus responde: 'É lícito fazer o bem nos sábados' — valorizando a vida humana acima do legalismo."),
        ("Marcos 3:1-5", "Relato paralelo da cura da mão ressequida e a compaixão de Jesus."),
        ("Lucas 6:6-10", "Relato em Lucas destacando o contraste entre misericórdia e rigidez religiosa."),
        ("Oseias 6:6", "Misericórdia quero, e não sacrifício — princípio citado por Jesus em Mateus 12:7."),
    ],
    "joao 3:16": [
        ("Romanos 5:8", "Deus prova o seu amor para conosco em que Cristo morreu por nós sendo nós ainda pecadores."),
        ("1 João 4:9-10", "Nisto se manifestou o amor de Deus: enviou seu Filho unigênito para vivermos por meio dele."),
        ("Efésios 2:8-9", "Pela graça sois salvos, mediante a fé; não vem de obras."),
        ("Isaías 53:5-6", "Profecia messiânica do Servo Sofredor ferido pelas nossas transgressões."),
    ],
    "salmos 23": [
        ("João 10:11", "Jesus declara: 'Eu sou o bom Pastor; o bom Pastor dá a sua vida pelas ovelhas.'"),
        ("Ezequiel 34:11-15", "Deus promete apascentar pessoalmente o seu rebanho."),
        ("Isaías 40:11", "Como pastor apascentará o seu rebanho e recolherá os cordeiros nos braços."),
        ("Apocalipse 7:17", "O Cordeiro no trono os apascentará e os guiará às fontes das águas da vida."),
    ],
    "proverbios 3:5-6": [
        ("Salmos 37:5", "Entrega o teu caminho ao Senhor, confia nele, e o mais ele fará."),
        ("Jeremias 17:7", "Bendito o homem que confia no Senhor e cuja esperança é o Senhor."),
        ("Tiago 1:5", "Se algum de vós tem falta de sabedoria, peça-a a Deus."),
    ],
    "filipenses 4:6-7": [
        ("1 Pedro 5:7", "Lançando sobre ele toda a vossa ansiedade, porque ele tem cuidado de vós."),
        ("Mateus 6:33-34", "Buscai primeiro o Reino de Deus e a sua justiça."),
        ("Isaías 26:3", "Tu conservarás em perfeita paz aquele cujo propósito é firme, porque confia em ti."),
    ],
    "romanos 8:28": [
        ("Gênesis 50:20", "Vós intentastes o mal contra mim, porém Deus o tornou em bem."),
        ("Jeremias 29:11", "Planos de paz e não de mal, para vos dar um futuro e uma esperança."),
        ("Efésios 1:11", "Nele fomos feitos herança, predestinados segundo o propósito daquele que faz todas as coisas."),
    ],
}

# Estudos teológicos aprofundados (Bíblia, Jesus, Criação, Espírito Santo, Graça/Salvação)
_THEOLOGY_STUDIES: dict[str, dict[str, Any]] = {
    "biblia": {
        "title": "A Bíblia Sagrada — Estrutura, Cânon e Hermenêutica",
        "overview": (
            "A Bíblia é uma biblioteca de 66 livros (39 no Antigo Testamento e 27 no Novo Testamento), "
            "escritos ao longo de ~1.500 anos por cerca de 40 autores em 3 idiomas (hebraico, aramaico e grego), "
            "unificados por uma única grande narrativa redentora centrada em Deus e em Jesus Cristo."
        ),
        "sections": [
            ("Divisão do AT (39)", "Pentateuco (5), Históricos (12), Poéticos/Sabedoria (5), Profetas Maiores (5), Profetas Menores (12)."),
            ("Divisão do NT (27)", "Evangelhos (4), Histórico/Atos (1), Epístolas Paulinas (13), Epístolas Gerais (8), Profético/Apocalipse (1)."),
            ("Princípios de Hermenêutica", "Leia no contexto literário e histórico, compare Escritura com Escritura (referências cruzadas), observe o gênero (poesia, narrativa, epístola, apocalíptico) e aplique à vida prática."),
        ],
        "key_refs": ["2 Timóteo 3:16-17", "Salmos 119:105", "Hebreus 4:12", "Lucas 24:27"],
    },
    "jesus": {
        "title": "Jesus Cristo — Pessoa, Obra, Ensinamentos e Ressurreição",
        "overview": (
            "Centro de toda a Escritura: plenamente Deus e plenamente homem (encarnação), Jesus cumpriu as profecias "
            "messiânicas do Antigo Testamento, anunciou o Reino de Deus, ensinou com autoridade e misericórdia, "
            "entregou sua vida na cruz pela reconciliação da humanidade e ressuscitou ao terceiro dia."
        ),
        "sections": [
            ("Identidade (Cristologia)", "O Verbo eterno feito carne (João 1:1,14), Filho de Deus, Messias/Cristo, Cordeiro de Deus e Senhor."),
            ("Ensinamentos Centrais", "Sermão do Monte (Mateus 5–7), amor a Deus e ao próximo (Mateus 22:37-40), misericórdia acima do legalismo (Mateus 12:10-12), perdão e humildade servidora."),
            ("Obra Redentora", "Vida sem pecado, sacrifício substitutivo na cruz, ressurreição histórica (1 Coríntios 15:3-8), ascensão e promessa de retorno."),
        ],
        "key_refs": ["João 1:1-14", "Mateus 5:3-12", "Filipenses 2:5-11", "Colossenses 1:15-20", "Mateus 12:10-12"],
    },
    "criacao": {
        "title": "Teologia Bíblica da Criação — Origem, Propósito e Mordomia",
        "overview": (
            "As Escrituras abrem declarando que o universo não é fruto do acaso, mas obra intencional de um Deus pessoal, "
            "eterno e sábio ('No princípio, criou Deus os céus e a terra'). A criação revela ordem, beleza e propósito."
        ),
        "sections": [
            ("Criação Ex Nihilo & Ordem", "Deus chama à existência pela Sua Palavra (Gênesis 1; Salmos 33:6-9; Hebreus 11:3), separando, formando e preenchendo com vida e declarando tudo 'muito bom'."),
            ("Imago Dei (Imagem de Deus)", "O ser humano (homem e mulher) é criado à imagem e semelhança de Deus (Gênesis 1:26-28), dotado de dignidade, criatividade, razão, moralidade e vocação relacional."),
            ("Mandato Cultural & Nova Criação", "O trabalho e o cuidado do mundo precedem a queda (Gênesis 2:15); em Cristo, Deus inicia a restauração de todas as coisas rumo aos novos céus e nova terra (Apocalipse 21:1-5)."),
        ],
        "key_refs": ["Gênesis 1:1", "Gênesis 1:26-28", "Salmos 19:1-4", "Colossenses 1:16-17", "Apocalipse 21:1-5"],
    },
    "espirito_santo": {
        "title": "O Espírito Santo — Consolador, Santificação e Dons",
        "overview": (
            "A terceira pessoa da Trindade: presente desde a criação (Gênesis 1:2), derramado em Pentecostes (Atos 2), "
            "habita nos crentes para consolar, ensinar, convencer, produzir o fruto do Espírito e capacitar para o serviço."
        ),
        "sections": [
            ("Fruto do Espírito", "Amor, alegria, paz, paciência, amabilidade, bondade, fidelidade, mansidão e domínio próprio (Gálatas 5:22-23)."),
            ("Ação Prática", "Guia em toda a verdade (João 16:13), intercede nas fraquezas (Romanos 8:26) e concede dons para edificação mútua (1 Coríntios 12)."),
        ],
        "key_refs": ["João 14:26", "Atos 1:8", "Romanos 8:14-16", "Gálatas 5:22-23"],
    },
    "graca_salvacao": {
        "title": "Graça, Fé e Salvação — A Nova Aliança em Cristo",
        "overview": (
            "A salvação nas Escrituras é dom gratuito de Deus (graça), recebido mediante a fé em Jesus Cristo, "
            "resultando em perdão, nova vida e boas obras como fruto (e não moeda de compra)."
        ),
        "sections": [
            ("Justificação & Adoção", "Declarados justos em Cristo pela fé (Romanos 5:1) e adotados como filhos de Deus (João 1:12; Gálatas 4:4-7)."),
            ("Santificação Prática", "Transformação progressiva do caráter, renovação da mente (Romanos 12:2) e serviço fiel no cotidiano."),
        ],
        "key_refs": ["Efésios 2:8-10", "Romanos 5:1-2", "Romanos 8:1", "Tito 3:4-7"],
    },
}


class BibleWisdomService:
    """Serviço Teológico & Bíblico v9.0 (66 livros, múltiplas traduções NVI/ARA/ACF/NTLH/KJV/Almeida + cache D:\\)."""

    API_BASE = "https://bible-api.com/{ref}?translation={translation}"
    ABIBLIA_API_BASE = "https://www.abibliadigital.com.br/api/verses/{ver}/{book}/{chapter}"

    def __init__(
        self,
        http_client: ResilientHttpClient | None = None,
        default_translation: str = "nvi",
        api_token: str = "",
        storage_manager: Any = None,
        fallback_cache_dir: Path | None = None,
    ) -> None:
        self._http = http_client or ResilientHttpClient(timeout_seconds=8)
        self._logger = logging.getLogger("jarvis.sensors.bible")
        self._default_translation = (
            default_translation.strip().lower()
            if default_translation and default_translation.strip().lower() in SUPPORTED_BIBLE_TRANSLATIONS
            else "nvi"
        )
        self._api_token = (api_token or "").strip()
        self._storage_manager = storage_manager
        self._fallback_cache_dir = fallback_cache_dir
        self._cache_lock = threading.Lock()
        self._cache: dict[str, tuple[float, BiblePassage]] = {}
        self._book_lookup: dict[str, tuple[str, str, str, str]] = {}
        self._job_entry: tuple[str, str, str, str] = (
            "Jó",
            "Job",
            "AT • Poético — Sofrimento, soberania de Deus e perseverança.",
            "jo",
        )
        for key, pt_name, en_slug, aliases, info in _CANON_BOOKS:
            entry = (pt_name, en_slug, info, key)
            if key == "jo":
                self._job_entry = entry
            self._book_lookup[key] = entry
            self._book_lookup[normalize_text(en_slug)] = entry
            for al in aliases:
                al_norm = normalize_text(al)
                # Não deixa 'jo' (João) sobrescrever a entrada de 'jo' (Jó)
                if al_norm == "jo" and key == "joao":
                    continue
                self._book_lookup[al_norm] = entry

    @property
    def default_translation(self) -> str:
        return self._default_translation

    def set_default_translation(self, version: str) -> tuple[bool, str]:
        code = (version or "").strip().lower()
        if code not in SUPPORTED_BIBLE_TRANSLATIONS:
            avail = ", ".join(sorted(SUPPORTED_BIBLE_TRANSLATIONS.keys()))
            return False, f"Tradução '{version}' não suportada. Use: {avail}."
        self._default_translation = code
        label = SUPPORTED_BIBLE_TRANSLATIONS[code][0]
        return True, f"Tradução bíblica padrão definida para {label} ({code.upper()})."

    def _resolve_disk_cache_dir(self) -> Path | None:
        """Retorna pasta de cache persistido no HD externo (D:\\JARVIS_KB\\bible_cache) ou fallback local."""
        if self._storage_manager is not None:
            try:
                st = self._storage_manager.resolve_storage()
                d = Path(st.active_root) / "bible_cache"
                d.mkdir(parents=True, exist_ok=True)
                return d
            except OSError:
                pass
        if self._fallback_cache_dir is not None:
            try:
                self._fallback_cache_dir.mkdir(parents=True, exist_ok=True)
                return self._fallback_cache_dir
            except OSError:
                pass
        return None

    def _disk_cache_get(self, cache_key: str) -> BiblePassage | None:
        cache_dir = self._resolve_disk_cache_dir()
        if cache_dir is None:
            return None
        safe_name = re.sub(r"[^a-z0-9_-]+", "_", cache_key.lower()).strip("_")[:90] + ".json"
        fpath = cache_dir / safe_name
        if not fpath.exists():
            return None
        try:
            obj = json.loads(fpath.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("text"):
                return BiblePassage(
                    reference=str(obj.get("reference") or ""),
                    translation=str(obj.get("translation") or ""),
                    text=str(obj["text"]),
                    book_info=str(obj.get("book_info") or ""),
                    source=str(obj.get("source") or "cache local HD"),
                    available=True,
                )
        except (OSError, json.JSONDecodeError):
            return None
        return None

    def _disk_cache_put(self, cache_key: str, passage: BiblePassage) -> None:
        cache_dir = self._resolve_disk_cache_dir()
        if cache_dir is None or not passage.available or not passage.text:
            return
        safe_name = re.sub(r"[^a-z0-9_-]+", "_", cache_key.lower()).strip("_")[:90] + ".json"
        fpath = cache_dir / safe_name
        try:
            payload = {
                "reference": passage.reference,
                "translation": passage.translation,
                "text": passage.text,
                "book_info": passage.book_info,
                "source": f"{passage.source} [Cache HD]",
            }
            fpath.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass

    def resolve_book(self, raw_book: str, chapter_hint: int | None = None) -> tuple[str, str, str] | None:
        resolved = self._resolve_book_full(raw_book, chapter_hint=chapter_hint)
        if resolved is None:
            return None
        return resolved[0], resolved[1], resolved[2]

    def _resolve_book_full(self, raw_book: str, chapter_hint: int | None = None) -> tuple[str, str, str, str] | None:
        raw_clean = raw_book.strip().lower().rstrip(".")
        if raw_clean == "jó":
            return self._job_entry
        norm = normalize_text(raw_book).replace(".", "")
        if norm == "jo":
            if chapter_hint is not None and chapter_hint > 21:
                return self._job_entry
            # 'Jo 3:16' (sem acento, cap <= 21) -> João; 'Jó' (com acento) já foi resolvido acima
            return self._book_lookup.get("joao", self._job_entry)
        if norm in self._book_lookup:
            return self._book_lookup[norm]
        spaced = re.sub(r"^([1-3])[°ºªo]?\s*([a-z])", r"\1 \2", norm)
        return self._book_lookup.get(spaced)

    def parse_reference(self, raw_ref: str) -> tuple[str, str, str, str] | None:
        """Converte referência PT-BR (ex.: 'Mateus 12:10', 'João 3:16-18', 'Jó 38', '1 Co 13:4-7')."""
        clean = re.sub(r"[?!;]+$", "", raw_ref.strip()).replace(",", ":").strip()
        m = re.match(r"^([1-3]?(?:[º°ªo])?\s*[A-Za-zÀ-ÿ.]+(?:\s+[A-Za-zÀ-ÿ]+){0,2})\s+(\d+)(?::(\d+(?:[-–]\d+)?))?$", clean)
        if not m:
            return None
        book_part, chapter, verses = m.group(1).strip(), m.group(2), m.group(3)
        if verses:
            verses = verses.replace("–", "-")
        resolved = self._resolve_book_full(book_part, chapter_hint=int(chapter))
        if resolved is None:
            return None
        pt_name, en_slug, info, _canon_key = resolved
        suffix = f"{chapter}:{verses}" if verses else chapter
        pt_ref = f"{pt_name} {suffix}"
        api_ref = f"{en_slug} {suffix}"
        norm_key = normalize_text(pt_ref)
        return pt_ref, api_ref, norm_key, info

    def _fetch_abibliadigital(
        self,
        canon_key: str,
        chapter: int,
        verses_spec: str | None,
        version_code: str,
    ) -> str | None:
        """Consulta abibliadigital.com.br (NVI, ARA, ACF, NTLH) com token opcional."""
        ab_book = _ABIBLIA_BOOK_SLUGS.get(canon_key)
        if not ab_book:
            return None
        ab_ver = SUPPORTED_BIBLE_TRANSLATIONS[version_code][2]
        headers = {"Authorization": f"Bearer {self._api_token}"} if self._api_token else None
        url = self.ABIBLIA_API_BASE.format(ver=ab_ver, book=ab_book, chapter=chapter)
        if verses_spec and "-" not in verses_spec and verses_spec.isdigit():
            url = f"{url}/{verses_spec}"
        resp = self._http.get_json(url, headers=headers)
        if not resp.ok or not isinstance(resp.data, dict):
            return None
        # Retorno de versículo único
        if resp.data.get("text"):
            return re.sub(r"\s+", " ", str(resp.data["text"])).strip()
        # Retorno de capítulo completo -> filtra intervalo se informado
        verses_list = resp.data.get("verses")
        if isinstance(verses_list, list) and verses_list:
            v_start, v_end = 1, 999
            if verses_spec and "-" in verses_spec:
                p = verses_spec.split("-", 1)
                if p[0].isdigit() and p[1].isdigit():
                    v_start, v_end = int(p[0]), int(p[1])
            picked = [
                str(v.get("text") or "").strip()
                for v in verses_list
                if isinstance(v, dict) and v_start <= int(v.get("number") or 0) <= v_end
            ]
            joined = " ".join(x for x in picked if x).strip()
            if joined:
                return re.sub(r"\s+", " ", joined)
        return None

    def lookup_passage(self, reference: str, translation: str | None = None) -> BiblePassage:
        """Busca texto bíblico em múltiplas traduções (NVI, ARA, ACF, NTLH, KJV, Almeida) + cache HD + offline."""
        # Permite informar tradução inline no fim da referência (ex.: "Mateus 12:10 nvi")
        ref_clean = reference.strip()
        chosen_ver = (translation or "").strip().lower()
        if not chosen_ver:
            parts = ref_clean.rsplit(None, 1)
            if len(parts) == 2 and parts[1].lower() in SUPPORTED_BIBLE_TRANSLATIONS:
                ref_clean = parts[0].strip()
                chosen_ver = parts[1].lower()
            else:
                chosen_ver = self._default_translation
        if chosen_ver not in SUPPORTED_BIBLE_TRANSLATIONS:
            chosen_ver = self._default_translation

        ver_label, provider_pref, _ab_code = SUPPORTED_BIBLE_TRANSLATIONS[chosen_ver]

        parsed = self.parse_reference(ref_clean)
        if parsed is None:
            return BiblePassage(
                reference=reference,
                translation=ver_label,
                text="",
                available=False,
                error=f"Não reconheci a referência bíblica '{reference}'. Exemplos: 'Mateus 12:10', 'João 3:16 nvi', 'Salmos 23'.",
            )
        pt_ref, api_ref, norm_key, book_info = parsed
        cache_key = f"{chosen_ver}:{norm_key}"

        # 1) Cache em RAM (30 min, thread-safe, com teto 128 entradas)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._cache.get(cache_key)
        if cached is not None and (now - cached[0]) < 1800.0:
            return cached[1]

        # 2) Cache persistido no HD externo (D:\JARVIS_KB\bible_cache) ou local
        disk_hit = self._disk_cache_get(cache_key)
        if disk_hit is not None:
            with self._cache_lock:
                if len(self._cache) > 128:
                    self._cache.clear()
                self._cache[cache_key] = (now, disk_hit)
            return disk_hit

        # 3) Consulta online conforme a versão solicitada
        online_text: str | None = None
        online_source = ""
        m_parts = re.match(r"^(.+?)\s+(\d+)(?::(\d+(?:-\d+)?))?$", pt_ref)
        if provider_pref == "abibliadigital" and m_parts:
            b_full = self._resolve_book_full(m_parts.group(1), chapter_hint=int(m_parts.group(2)))
            if b_full is not None:
                online_text = self._fetch_abibliadigital(
                    canon_key=b_full[3],
                    chapter=int(m_parts.group(2)),
                    verses_spec=m_parts.group(3),
                    version_code=chosen_ver,
                )
                if online_text:
                    online_source = f"abibliadigital.com.br ({chosen_ver.upper()})"

        # Fallback online via bible-api.com (Almeida ou KJV, zero API key)
        if not online_text:
            api_tr = "kjv" if chosen_ver == "kjv" else "almeida"
            url = self.API_BASE.format(ref=quote(api_ref, safe=":"), translation=api_tr)
            resp = self._http.get_json(url)
            if resp.ok and isinstance(resp.data, dict) and resp.data.get("text"):
                online_text = re.sub(r"\s+", " ", str(resp.data.get("text") or "")).strip()
                online_source = f"bible-api.com ({api_tr.upper()})"
                if api_tr != chosen_ver and chosen_ver != "almeida":
                    ver_label = f"{SUPPORTED_BIBLE_TRANSLATIONS['almeida'][0]} (fallback de {chosen_ver.upper()})"

        if online_text:
            passage = BiblePassage(
                reference=pt_ref,
                translation=ver_label,
                text=online_text[:2200],
                book_info=book_info,
                source=online_source,
                available=True,
            )
            with self._cache_lock:
                if len(self._cache) > 128:
                    self._cache.clear()
                self._cache[cache_key] = (now, passage)
            self._disk_cache_put(cache_key, passage)
            return passage

        # 4) Fallback offline multi-tradução (NVI, ARA, ACF, NTLH, KJV, Almeida)
        mv = _MULTI_VERSION_OFFLINE.get(norm_key)
        if mv:
            txt = mv.get(chosen_ver) or mv.get("nvi") or mv.get("almeida") or next(iter(mv.values()))
            actual_ver = chosen_ver if chosen_ver in mv else ("nvi" if "nvi" in mv else "almeida")
            return BiblePassage(
                reference=pt_ref,
                translation=f"{SUPPORTED_BIBLE_TRANSLATIONS[actual_ver][0]} (Offline)",
                text=txt,
                book_info=book_info,
                source="acervo multi-tradução offline JARVIS",
                available=True,
            )

        if norm_key in _OFFLINE_PASSAGES:
            off_ref, off_txt = _OFFLINE_PASSAGES[norm_key]
            return BiblePassage(
                reference=off_ref,
                translation="Almeida (Offline)",
                text=off_txt,
                book_info=book_info,
                source="acervo offline JARVIS",
                available=True,
            )

        return BiblePassage(
            reference=pt_ref,
            translation=ver_label,
            text="",
            book_info=book_info,
            available=False,
            error=f"Sem conexão com a API bíblica no momento, mas o livro é: {book_info}",
        )

    def compare_translations(
        self,
        reference: str,
        versions: tuple[str, ...] = ("nvi", "ara", "ntlh", "kjv"),
    ) -> dict[str, Any]:
        """Compara uma passagem em múltiplas traduções lado a lado."""
        items: list[dict[str, str]] = []
        ref_resolved = reference
        book_info = ""
        for ver in versions:
            p = self.lookup_passage(reference, translation=ver)
            if p.available:
                ref_resolved = p.reference
                book_info = book_info or p.book_info
                items.append({"version": ver.upper(), "translation": p.translation, "text": p.text})
        return {
            "reference": ref_resolved,
            "book_info": book_info,
            "comparisons": items,
            "cross_references": self.get_cross_references(ref_resolved),
        }

    def get_cross_references(self, reference: str) -> list[dict[str, str]]:
        """Retorna referências cruzadas bíblicas (AT <-> NT) para uma passagem."""
        parsed = self.parse_reference(reference)
        norm = parsed[2] if parsed else normalize_text(reference)
        direct = _CROSS_REFERENCES.get(norm)
        if not direct:
            # Tenta pelo capítulo inteiro (ex.: "salmos 23:1" -> "salmos 23")
            chap_key = norm.split(":", 1)[0]
            direct = _CROSS_REFERENCES.get(chap_key)
        if direct:
            return [{"reference": r, "note": n} for r, n in direct]
        return [
            {"reference": "2 Timóteo 3:16-17", "note": "Toda a Escritura é inspirada por Deus e útil para o ensino."},
            {"reference": "Salmos 119:105", "note": "Lâmpada para os meus pés é a tua palavra e luz para o meu caminho."},
        ]

    def get_theology_study(self, topic: str) -> dict[str, Any] | None:
        """Retorna estudo teológico estruturado (Bíblia, Jesus, Criação, Espírito Santo, Graça ou contexto de livro)."""
        norm = normalize_text(topic)
        if not norm:
            return None
        aliases = {
            "a biblia": "biblia",
            "escrituras": "biblia",
            "canon": "biblia",
            "hermeneutica": "biblia",
            "jesus cristo": "jesus",
            "cristo": "jesus",
            "cristologia": "jesus",
            "evangelho": "jesus",
            "a criacao": "criacao",
            "genesis": "criacao",
            "origem": "criacao",
            "espirito santo": "espirito_santo",
            "espirito": "espirito_santo",
            "graca": "graca_salvacao",
            "salvacao": "graca_salvacao",
            "fe e salvacao": "graca_salvacao",
        }
        key = aliases.get(norm, norm)
        if key in _THEOLOGY_STUDIES:
            return {"topic": key, **_THEOLOGY_STUDIES[key]}
        for k in _THEOLOGY_STUDIES:
            if k in norm:
                return {"topic": k, **_THEOLOGY_STUDIES[k]}
        # Se for nome de livro da Bíblia, retorna contexto histórico/literário do livro
        book = self._resolve_book_full(topic)
        if book is not None:
            pt_name, en_slug, info, canon_key = book
            return {
                "topic": f"livro:{canon_key}",
                "title": f"Contexto Histórico & Literário — {pt_name} ({en_slug})",
                "overview": info,
                "sections": [
                    ("Lugar no Cânon", info),
                    ("Estudo Prático", f"Diga 'ler biblia {pt_name} 1:1-5 nvi' ou 'comparar versoes {pt_name} 1:1' para aprofundar."),
                ],
                "key_refs": [f"{pt_name} 1:1"],
            }
        return None

    def list_theology_topics(self) -> list[str]:
        return sorted(_THEOLOGY_STUDIES.keys())

    @staticmethod
    def list_translations() -> list[dict[str, str]]:
        return [{"code": k.upper(), "name": v[0]} for k, v in SUPPORTED_BIBLE_TRANSLATIONS.items()]

    def get_proverb_of_the_day(self, today: date | None = None) -> tuple[int, BiblePassage]:
        """Retorna o capítulo de Provérbios correspondente ao dia do mês (1..31) — hábito clássico de sabedoria."""
        d = today or date.today()
        chapter = max(1, min(31, d.day))
        # Busca versículos-chave iniciais do capítulo do dia para leitura rápida e sucinta
        passage = self.lookup_passage(f"Provérbios {chapter}:1-6")
        return chapter, passage

    def search_by_theme(self, raw_theme: str) -> dict[str, Any] | None:
        """Retorna versículos, reflexão e passo prático para um tema da vida espiritual ou cotidiana."""
        norm = normalize_text(raw_theme)
        if not norm:
            return None
        if norm in _THEMES_TREASURY:
            return {"theme": norm, **_THEMES_TREASURY[norm]}
        if norm in _THEME_SYNONYMS:
            key = _THEME_SYNONYMS[norm]
            return {"theme": key, **_THEMES_TREASURY[key]}
        for raw_w in norm.split():
            word = re.sub(r"[^a-z0-9]+", "", raw_w)
            if not word:
                continue
            if word in _THEMES_TREASURY:
                return {"theme": word, **_THEMES_TREASURY[word]}
            if word in _THEME_SYNONYMS:
                key = _THEME_SYNONYMS[word]
                return {"theme": key, **_THEMES_TREASURY[key]}
        return None

    def list_themes(self) -> list[str]:
        return sorted(_THEMES_TREASURY.keys())

    @staticmethod
    def list_canon_books() -> list[str]:
        """Retorna os 66 livros do cânon bíblico em português."""
        return [entry[1] for entry in _CANON_BOOKS]

    def get_daily_devotional(self, today: date | None = None) -> DailyDevotional:
        """Gera o Devocional Diário determinístico para o dia atual (versículo + reflexão + ação + oração)."""
        d = today or date.today()
        keys = sorted(_THEMES_TREASURY.keys())
        chosen_key = keys[d.toordinal() % len(keys)]
        item = _THEMES_TREASURY[chosen_key]
        ref, vtxt = item["verses"][0]
        return DailyDevotional(
            date_iso=d.isoformat(),
            theme=item["title"],
            reference=ref,
            verse_text=vtxt,
            reflection=item["reflection"],
            daily_action=item["action"],
            short_prayer=item["prayer"],
        )

    @staticmethod
    def get_reading_plans() -> str:
        return (
            "Planos de Leitura Bíblica disponíveis:\n"
            "  1. Provérbios em 31 dias: 1 capítulo por dia conforme o dia do mês (diga 'proverbio do dia').\n"
            "  2. Evangelhos em 30 dias: Mateus, Marcos, Lucas e João (~3 capítulos/dia — foco em Cristo).\n"
            "  3. Salmos de Confiança: Salmos 1, 23, 27, 37, 46, 91, 103, 121 e 139.\n"
            "  4. Sabedoria Prática (14 dias): Tiago (5 caps), Filipenses (4 caps), Efésios (6 caps).\n"
            "Use 'ler biblia <Livro Cap:Ver>' ou 'o que a biblia diz sobre <tema>' a qualquer momento."
        )
