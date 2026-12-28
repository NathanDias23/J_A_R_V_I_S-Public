"""Sensor de pesquisa/estudo na web e manchetes de notícias com resumo estruturado."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, unquote, urlparse

from core.models import local_now
from sensors.http_client import ResilientHttpClient


@dataclass(frozen=True)
class ResearchResult:
    """Resultado estruturado de estudo/pesquisa na internet pronto para consulta e arquivamento."""

    query: str
    title: str
    summary: str
    details: str
    source: str
    source_url: str
    fetched_at: str
    related_topics: tuple[str, ...] = field(default_factory=tuple)
    success: bool = True
    error: str | None = None


@dataclass(frozen=True)
class NewsItem:
    """Item de notícia obtido via feed RSS público."""

    title: str
    source: str
    published_at: str
    link: str


class WebResearchSensor:
    """Pesquisa tópicos (Wikipedia PT/EN + DuckDuckGo) e coleta manchetes de notícias (RSS)."""

    def __init__(self, http_client: ResilientHttpClient) -> None:
        self._http = http_client

    def research_topic(self, query: str) -> ResearchResult:
        """Pesquisa um assunto na internet e devolve resumo estruturado com fonte e data."""
        clean_query = query.strip()
        ts = local_now().isoformat(timespec="seconds")
        if not clean_query:
            return ResearchResult(
                query="",
                title="",
                summary="",
                details="",
                source="",
                source_url="",
                fetched_at=ts,
                success=False,
                error="Informe um assunto para pesquisar.",
            )

        # 1) Wikipedia em Português
        wiki_pt = self._query_wikipedia(clean_query, lang="pt", fetched_at=ts)
        if wiki_pt is not None:
            return wiki_pt

        # 2) DuckDuckGo Instant Answer
        ddg = self._query_duckduckgo(clean_query, fetched_at=ts)
        if ddg is not None:
            return ddg

        # 3) Wikipedia em Inglês como fallback amplo (ótimo para termos técnicos)
        wiki_en = self._query_wikipedia(clean_query, lang="en", fetched_at=ts)
        if wiki_en is not None:
            return wiki_en

        # 4) Busca web ao vivo (DuckDuckGo HTML + Google News RSS para eventos atuais e perguntas livres)
        live = self._query_live_web(clean_query, fetched_at=ts)
        if live is not None:
            return live

        return ResearchResult(
            query=clean_query,
            title=clean_query,
            summary="Não foi possível localizar um resumo estruturado online para esse termo no momento.",
            details=(
                "Verifique a conexão com a internet ou reformule a pesquisa com um termo mais específico."
            ),
            source="WebSearch",
            source_url="",
            fetched_at=ts,
            success=False,
            error="Nenhum provedor retornou resumo para a consulta.",
        )

    def search_live_snippets(self, query: str, limit: int = 5) -> list[dict[str, str]]:
        """Busca resultados recentes na web aberta via DuckDuckGo HTML Lite + Google News RSS."""
        clean_query = query.strip()
        if not clean_query:
            return []

        results: list[dict[str, str]] = []
        ddg_resp = self._http.get_text(
            "https://html.duckduckgo.com/html/",
            params={"q": clean_query, "kl": "br-pt"},
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        if ddg_resp.ok and ddg_resp.text:
            link_matches = re.findall(
                r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                ddg_resp.text,
                re.IGNORECASE | re.DOTALL,
            )
            snip_matches = re.findall(
                r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(.*?)</div>',
                ddg_resp.text,
                re.IGNORECASE | re.DOTALL,
            )
            for idx, (raw_href, raw_title) in enumerate(link_matches[: max(1, limit)]):
                title = html.unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
                snippet = ""
                if idx < len(snip_matches):
                    raw_sn = snip_matches[idx][0] or snip_matches[idx][1]
                    snippet = html.unescape(re.sub(r"<[^>]+>", "", raw_sn)).strip()
                url = html.unescape(raw_href)
                parsed = urlparse(url)
                qs = parse_qs(parsed.query)
                if "uddg" in qs and qs["uddg"]:
                    url = unquote(qs["uddg"][0])
                if title:
                    results.append(
                        {
                            "title": title,
                            "snippet": snippet,
                            "url": url,
                            "source": "DuckDuckGo Web",
                        }
                    )

        # Complementa com manchetes recentes do Google News RSS para eventos atuais
        if len(results) < limit:
            news_items, _err = self.fetch_headlines(topic=clean_query, limit=limit - len(results))
            for item in news_items:
                results.append(
                    {
                        "title": item.title,
                        "snippet": f"Publicado em {item.published_at}" if item.published_at else "",
                        "url": item.link,
                        "source": item.source or "Google News",
                    }
                )
        return results[: max(1, limit)]

    def _query_live_web(self, query: str, fetched_at: str) -> ResearchResult | None:
        snippets = self.search_live_snippets(query, limit=5)
        if not snippets:
            return None
        top = snippets[0]
        summary_parts = [
            f"{item['title']}: {item['snippet']}" if item.get("snippet") else item["title"]
            for item in snippets[:3]
        ]
        details_lines = [
            f"- {item['title']} ({item['source']})\n  {item['snippet']}\n  {item['url']}".strip()
            for item in snippets
        ]
        return ResearchResult(
            query=query,
            title=top["title"][:120],
            summary=" | ".join(summary_parts)[:600],
            details="\n\n".join(details_lines),
            source=top["source"],
            source_url=top["url"],
            fetched_at=fetched_at,
            related_topics=tuple(item["title"][:80] for item in snippets[1:4]),
            success=True,
        )

    def _query_wikipedia(self, query: str, lang: str, fetched_at: str) -> ResearchResult | None:
        search_url = f"https://{lang}.wikipedia.org/w/api.php"
        search_resp = self._http.get_json(
            search_url,
            params={
                "action": "opensearch",
                "search": query,
                "limit": 4,
                "namespace": 0,
                "format": "json",
            },
        )
        if not search_resp.ok or not isinstance(search_resp.data, list) or len(search_resp.data) < 2:
            return None

        titles = search_resp.data[1]
        if not isinstance(titles, list) or not titles:
            return None

        best_title = str(titles[0])
        related = tuple(str(t) for t in titles[1:4])
        encoded_title = quote(best_title.replace(" ", "_"), safe="")
        summary_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded_title}"
        sum_resp = self._http.get_json(summary_url)
        if not sum_resp.ok or not isinstance(sum_resp.data, dict):
            return None

        extract = str(sum_resp.data.get("extract") or "").strip()
        if not extract:
            return None

        page_url = ""
        content_urls = sum_resp.data.get("content_urls")
        if isinstance(content_urls, dict):
            desktop = content_urls.get("desktop")
            if isinstance(desktop, dict):
                page_url = str(desktop.get("page") or "")

        description = str(sum_resp.data.get("description") or "").strip()
        summary_short = extract if len(extract) <= 420 else extract[:417].rstrip() + "..."
        details = f"{description}\n\n{extract}".strip() if description else extract

        return ResearchResult(
            query=query,
            title=str(sum_resp.data.get("title") or best_title),
            summary=summary_short,
            details=details,
            source=f"Wikipedia ({lang.upper()})",
            source_url=page_url,
            fetched_at=fetched_at,
            related_topics=related,
            success=True,
        )

    def _query_duckduckgo(self, query: str, fetched_at: str) -> ResearchResult | None:
        resp = self._http.get_json(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
        )
        if not resp.ok or not isinstance(resp.data, dict):
            return None

        abstract = str(resp.data.get("AbstractText") or "").strip()
        if not abstract:
            return None

        heading = str(resp.data.get("Heading") or query).strip()
        source = str(resp.data.get("AbstractSource") or "DuckDuckGo").strip()
        url = str(resp.data.get("AbstractURL") or "").strip()
        related: list[str] = []
        for item in resp.data.get("RelatedTopics") or []:
            if isinstance(item, dict) and item.get("Text"):
                related.append(str(item["Text"])[:100])
            if len(related) >= 3:
                break

        return ResearchResult(
            query=query,
            title=heading,
            summary=abstract[:420],
            details=abstract,
            source=source,
            source_url=url,
            fetched_at=fetched_at,
            related_topics=tuple(related),
            success=True,
        )

    def fetch_headlines(self, topic: str | None = None, limit: int = 5) -> tuple[list[NewsItem], str | None]:
        """Coleta manchetes recentes em português via RSS público do Google News."""
        if topic and topic.strip():
            url = "https://news.google.com/rss/search"
            params = {
                "q": topic.strip(),
                "hl": "pt-BR",
                "gl": "BR",
                "ceid": "BR:pt-419",
            }
        else:
            url = "https://news.google.com/rss"
            params = {"hl": "pt-BR", "gl": "BR", "ceid": "BR:pt-419"}

        resp = self._http.get_text(url, params=params)
        if not resp.ok:
            return [], f"Não foi possível consultar notícias agora: {resp.error}"

        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            return [], f"Feed de notícias retornou formato inesperado: {exc}"

        items: list[NewsItem] = []
        for item_el in root.findall(".//item")[: max(1, limit)]:
            title = (item_el.findtext("title") or "").strip()
            link = (item_el.findtext("link") or "").strip()
            pub_date = (item_el.findtext("pubDate") or "").strip()
            source_el = item_el.find("source")
            source = (source_el.text or "Google News").strip() if source_el is not None else "Google News"
            if title:
                items.append(NewsItem(title=title, source=source, published_at=pub_date, link=link))

        return items, None
