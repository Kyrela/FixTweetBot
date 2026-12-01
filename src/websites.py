"""
Allows fixing links from various websites.
"""
import logging
import re
from typing import Type, Iterable, Callable

from database.models.CustomWebsite import CustomWebsite
from database.models.Event import *
from database.models.Guild import *
from src import utils

__all__ = ('WebsiteLink', 'websites')

_logger = logging.getLogger(__name__)


def call_if_valid(func: Callable) -> Callable:
    """
    A static method decorator that ensures the wrapped function is executed only if
    the instance is in a valid state. If the instance is not valid, a `ValueError`
    is raised.

    :param func: The function to be wrapped and whose execution is conditional
                 upon the validity of the instance.
    :return: A wrapper function that enforces a validity check before executing
             the wrapped function.
    """
    def wrapper(self, *args, **kwargs):
        """
        Represents a link to a website and provides functionality to validate it
        before executing specific operations. The static method `call_if_valid`
        is used as a decorator to ensure that any decorated method is only executed
        if the calling instance is valid.
        """
        if self.is_valid():
            return func(self, *args, **kwargs)
        raise ValueError("Invalid website link")
    return wrapper

class WebsiteLink:
    """Base class for all websites."""

    id: str

    def __init__(self, guild: Guild, url: str, spoiler: bool = False) -> None:
        """
        Initialize the website.

        :param guild: The guild where the link has been sent
        :param url: The URL to fix
        :param spoiler: Whether the link should be rendered as a spoiler
        """

        self.guild: Guild = guild
        self.url: str = url
        self.spoiler: bool = spoiler
        self._rendered: str | None = None

    def __str__(self) -> str:
        """
        Return the rendered link.
        
        Note: render() must be called before using str() on a WebsiteLink.
        """
        if self._rendered is None:
            raise RuntimeError("render() must be called before str()")
        return self._rendered

    @classmethod
    def if_valid(cls, *args, **kwargs) -> Self | None:
        """
        Return a website if the URL is valid.

        :param args: The arguments to pass to the constructor
        :param kwargs: The keyword arguments to pass to the constructor
        :return: The website if the URL is valid, None otherwise
        """

        self = cls(*args, **kwargs)
        return self if self.is_valid() else None

    def is_valid(self) -> bool:
        """
        Indicates if the link is valid.

        :return: True if the link is valid, False otherwise
        """

        raise NotImplementedError

    @call_if_valid
    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        """
        Get the fixed link and its hypertext label.
        :return: The fixed link and its hypertext label
        """
        raise NotImplementedError

    @call_if_valid
    async def get_author_url(self) -> tuple[str | None, str | None]:
        """
        Get the author link and its hypertext label.
        :return: The author link and its hypertext label
        """
        raise NotImplementedError

    @call_if_valid
    async def get_original_url(self) -> tuple[str | None, str | None]:
        """
        Get the original link and its hypertext label.
        :return: The original link and its hypertext label
        """
        raise NotImplementedError

    @call_if_valid
    async def render(self) -> str | None:
        """
        Render the fixed link according to the guild's settings and the context.
        The result is cached in _rendered for subsequent calls.

        :return: The rendered fixed link
        """

        if self._rendered is not None:
            return self._rendered

        fixed_url, fixed_label = await self.get_fixed_url()
        if not fixed_url:
            return None
        author_url, author_label = await self.get_author_url()
        original_url, original_label = await self.get_original_url()
        fixed_link = f"[{original_label}](<{original_url}>)"
        if author_url:
            mention_space = ' ' if author_label.startswith(('everyone', 'here')) else ''
            fixed_link += f" • [@{mention_space}{author_label}](<{author_url}>)"
        fixed_link += f" • [{fixed_label}]({fixed_url})"

        if self.spoiler:
            fixed_link = f"||{fixed_link} ||"

        self._rendered = fixed_link
        return self._rendered


class GenericWebsiteLink(WebsiteLink):
    """Represents a generic website link."""

    id: str
    hypertext_label: str
    fixer_name: str
    fix_domain: str
    subdomains: dict[str, str] | None = None
    is_translation: bool = False
    is_ssl: bool = True
    routes: dict[str, re.Pattern[str]] = {}

    def __init__(self, guild: Guild, url: str, spoiler: bool = False) -> None:
        """
        Initialize the website.

        :param guild: the guild where the link check is happening
        :param url: the URL of the website
        :param spoiler: Whether the link should be rendered as a spoiler
        """

        super().__init__(guild, url, spoiler)
        self.match, self.repl = self.get_match_and_repl()

    @classmethod
    def if_valid(cls, guild: Guild, url: str, spoiler: bool = False) -> Self | None:
        """
        Return a website if the URL is valid.

        :param guild: the guild where the link check is happening
        :param url: the URL to check
        :param spoiler: Whether the link should be rendered as a spoiler
        :return: the website if the URL is valid, None otherwise
        """

        if not guild[cls.id]:
            return None

        website = cls(guild, url, spoiler)
        return website if website.is_valid() else None

    def is_valid(self) -> bool:
        return bool(self.match)

    def get_repl(self, route: str, match: re.Match[str]) -> str:
        """
        Generate a replacement for the corresponding route, with named groups.
        :param route: the route to generate the replacement for
        :param match: the match for the corresponding route
        :return: the generated replacement
        """

        if route[0] != '/':
            route = '/' + route

        found_path_segments = [match[1] for match in re.finditer(r":(\w+)(?:\([^/]+\))?", route)]

        params = [
            g_name
            for g_name, g_value in match.groupdict().items()
            if g_name not in found_path_segments and g_value is not None and g_name not in ('domain', 'subdomain', 'anchor')
        ]

        route_repl = route
        route_repl = re.sub(r"/:(\w+)(?:\([^/]+\))?\?", r"", route_repl)
        route_repl = re.sub(r":(\w+)(?:\([^/]+\))?", r"\\g<\1>", route_repl)

        query_string_repl = ''
        if params:
            query_string_repl = '?' + '&'.join(rf"{param}=\g<{param}>" for param in params)

        return (
            ("https" if self.is_ssl else "http")
            + "://{domain}"
            + route_repl
            + "{post_path_segments}"
            + query_string_repl
        )

    def route_fix_post_path_segments(self) -> str:
        """
        Provide supplementary path segments for the fixed link.

        :return: the supplementary path segments
        """
        if not self.is_translation:
            return ""

        return f"/{self.guild.lang}" if self.guild[f"{self.id}_tr"] else ""

    def route_fix_subdomain(self) -> str:
        if not self.subdomains:
            return ''
        # noinspection PyTypeChecker
        return self.subdomains[self.guild[f"{self.id}_view"]]


    def get_match_and_repl(self) -> tuple[re.Match[str] | None, str | None]:
        """
        Get the match for the fixed link, if any, and generate a replacement for the corresponding route.

        :return: the match for the fixed link and the replacement for the corresponding route, or None if no match is found
        """

        for route, regex in self.routes.items():
            if match := regex.fullmatch(self.url):
                return match, self.get_repl(route, match)
        return None, None

    @call_if_valid
    def get_patched_url(self, domain, subdomain='', post_path_segments='') -> str:
        """
        Generate a patched URL based on the provided domain, subdomain, and post path segments.
        :param domain: The domain to use for the patched URL
        :param subdomain: The subdomain to prepend to the domain
        :param post_path_segments: The additional path segments to append to the URL
        :return: The patched URL as a string
        """
        repl = self.repl.replace(r'\g<author>', 'i')
        patched_url = self.match.expand(repl.format(
            domain=subdomain + domain,
            post_path_segments=post_path_segments
        ))
        return patched_url

    @call_if_valid
    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        fixed_url = self.get_patched_url(
            self.fix_domain,
            self.route_fix_subdomain(),
            self.route_fix_post_path_segments()
        )
        return fixed_url, self.fixer_name

    @call_if_valid
    async def get_author_url(self) -> tuple[str | None, str | None]:
        if not self.match.groupdict().get('username'):
            return None, None
        username = self.match["username"]
        user_link = (await self.get_original_url())[0].split(username)[0] + username
        return user_link, username

    @call_if_valid
    async def get_original_url(self) -> tuple[str | None, str | None]:
        subdomain = ""
        if self.match['subdomain'] and self.match['subdomain'] != 'www':
            subdomain = self.match['subdomain'] + '.'
        original_url = self.get_patched_url(self.match['domain'], subdomain)
        return original_url, self.hypertext_label


def generate_regex(domain_names: str|list[str], route: str, params: list[str] | None = None) -> re.Pattern[str]:
    """
    Generate a regex for the corresponding route, with named groups.
    :param domain_names: the domain name to generate the regex for
    :param route: the route to generate the regex for
    :param params: the parameters to generate the regex with
    :return: the generated regex
    """

    if route[0] != '/':
        route = '/' + route

    if isinstance(domain_names, str):
        domain_names = [domain_names]

    domain_regex = r"(?P<domain>" + '|'.join([re.escape(domain_name) for domain_name in domain_names]) + r")"

    route_regex = route
    route_regex = re.sub(r"/:(\w+)\(([^/]+)\)\?", r"(?:/(?:\2))?", route_regex)
    route_regex = re.sub(r"/:(\w+)\?", r"(?:/[^/?#]+)?", route_regex)
    route_regex = re.sub(r"([^?]):(\w+)\(([^/]+)\)", r"\1(?P<\2>\3)", route_regex)
    route_regex = re.sub(r"([^?]):(\w+)", r"\1(?P<\2>[^/?#]+)", route_regex)

    query_string_param_regexes = []
    if params:
        query_string_param_regexes = [rf"(?:(?=(?:\?|.*&){param}=(?P<{param}>[^&#]+)))?" for param in params]
    query_string_regex = r"/?(?:" + ''.join(query_string_param_regexes) + r"\?[^#]+)?\??"

    return re.compile(r"https?://(?:(?P<subdomain>[^.]+)\.)?" + domain_regex + route_regex + query_string_regex + r"(?:#(?P<anchor>.+)?)?", re.IGNORECASE)


def generate_routes(domain_names: str|list[str], routes: dict[str, list[str] | None]) -> dict[str, re.Pattern[str]]:
    """
    Generate regexes for the corresponding routes, with named groups.
    :param domain_names: the domain name to generate the regexes for
    :param routes: the routes to generate the regexes for
    :return: the generated regexes
    """

    return {
        route: generate_regex(domain_names, route, params)
        for route, params in routes.items()
    }


class EmbedEZLink(GenericWebsiteLink):
    fixer_name = "EmbedEZ"
    subdomains = {
        EmbedEzView.NORMAL: '',
        EmbedEzView.DIRECT_MEDIA: 'd.',
    }
    is_translation = True

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        subdomain = ""
        if self.match['subdomain'] and self.match['subdomain'] != 'www':
            subdomain = self.match['subdomain'] + '.'
        subdomain = self.route_fix_subdomain() + subdomain
        prepared_url = self.get_patched_url(self.match['domain'], subdomain, self.route_fix_post_path_segments())
        try:
            async with utils.session.get(
                    "https://embedez.com/api/v1/providers/combined",
                    headers={'Authorization': f'Bearer {discore.config.embedez_token}'} if discore.config.embedez_token else {},
                    params={'q': prepared_url}
            ) as response:
                if response.status != 200:
                    _logger.warning("EmbedEZ request error for link: %s (status code: %d, body: %s)", prepared_url, response.status, await response.text())
                    await Event.buff_cr({'name': 'embedez_fixer_error', 'data': {'link': prepared_url, 'status_code': response.status, 'response_body': await response.text()}})
                    return None, None
                search_hash = (await response.json())['data']['key']
                return f"https://embedez.com/embed/{search_hash}", self.fixer_name
        except asyncio.TimeoutError:
            _logger.warning("EmbedEZ request timeout for link: %s", prepared_url)
            await Event.buff_cr({'name': 'embedez_fixer_timeout', 'data': {'link': prepared_url}})
            return None, None


class TwitterLink(GenericWebsiteLink):
    """Twitter website."""

    id = 'twitter'
    hypertext_label = 'Tweet'
    fix_domain = "fxtwitter.com"
    fixer_name = "FxTwitter"
    is_translation = True
    subdomains = {
        FxEmbedView.NORMAL: '',
        FxEmbedView.GALLERY: 'g.',
        FxEmbedView.TEXT_ONLY: 't.',
        FxEmbedView.DIRECT_MEDIA: 'd.',
    }
    routes = generate_routes(
        ["twitter.com", "x.com", "nitter.net", "xcancel.com", "nitter.poast.org", "nitter.privacyredirect.com", "lightbrd.com", "nitter.space", "nitter.tiekoetter.com"],
        {
            "/i/status/:id": None,
            "/:username/status/:id": None,
            "/:username/status/:id/:media_type(photo|video)/:media_id": None,
    })

    @call_if_valid
    def get_patched_url(self, domain, subdomain='', post_path_segments='', replace_author: bool = True) -> str:
        repl = self.repl.replace(r'\g<username>', 'i') if replace_author else self.repl
        patched_url = self.match.expand(repl.format(
            domain=subdomain + domain,
            post_path_segments=post_path_segments
        ))
        return patched_url

    @call_if_valid
    async def get_author_url(self) -> tuple[str | None, str | None]:
        if not self.match.groupdict().get('username'):
            return None, None
        username = self.match["username"]
        user_link = "https://" + self.match['domain'] + '/' + username
        return user_link, username


class InstagramLink(GenericWebsiteLink):
    """Instagram website."""

    id = 'instagram'
    hypertext_label = 'Instagram'
    fix_domain = "oginstagram.com"
    fixer_name = "OGInstagram"
    routes = generate_routes(
        "instagram.com",
        {
            "/share/:media_type(p|reels?)?/:hash": ['img_index'],
            "/:username?/:media_type(p|reels?)/:id": ['img_index'],
            "/stories/:username/:id": None,
            "/:username": None,
    })
    subdomains = {
        InstagramView.NORMAL: '',
        InstagramView.DIRECT_MEDIA: 'd.',
        InstagramView.GALLERY: 'g.',
    }

    def is_valid(self) -> bool:
        return bool(self.match and (not 'username' in self.match.groupdict() or self.match['username'] != 'share'))


class TikTokLink(GenericWebsiteLink):
    """Tiktok website."""

    id = 'tiktok'
    hypertext_label = 'Tiktok'
    fix_domain = "tnktok.com"
    fixer_name = "fxTikTok"
    subdomains = {
        TiktokView.NORMAL: 'a.',
        TiktokView.GALLERY: '',
        TiktokView.DIRECT_MEDIA: 'd.',
    }
    routes = generate_routes(
        ["tiktok.com", "tt.site"],
        {
            "/t/:hash": None,
            "/@:username/:media_type(video|photo)/:id": None,
            "/:shortlink_type(t|embed)/:id": None,
            "/:id": None,
    })

    async def get_original_url(self) -> tuple[str | None, str | None]:
        if self.match['domain'] == 'tt.site' and self.match.groupdict().get('hash'):
            return f"https://www.tt.site/t/{self.match['hash']}", self.hypertext_label
        return await super().get_original_url()


class RedditLink(GenericWebsiteLink):
    """Reddit website."""

    id = 'reddit'
    hypertext_label = 'Reddit'
    fix_domain = "vxreddit.com"
    fixer_name = "vxreddit"
    routes = generate_routes(
        ["reddit.com", "redditmedia.com"],
        {
            "/:post_type(u|r|user)/:username/:type(comments|s)/:id/:slug?": None,
            "/:post_type(u|r|user)/:username/:type(comments|s)/:id/:slug/:comment": None,
            "/:id": None,
    })


class ThreadsLink(GenericWebsiteLink):
    """Threads website."""

    id = 'threads'
    hypertext_label = 'Threads'
    fix_domain = "fixthreads.seria.moe"
    fixer_name = "FixThreads"
    routes = generate_routes(
        ["threads.net", "threads.com"],
        {
            "/@:username/post/:id": None,
            "/share/:hash": None,
    })


class BlueskyLink(GenericWebsiteLink):
    """Bluesky website."""

    id = 'bluesky'
    hypertext_label = 'Bluesky'
    fix_domain = "fxbsky.app"
    fixer_name = "FxBluesky"
    subdomains = {
        FxEmbedView.NORMAL: '',
        FxEmbedView.DIRECT_MEDIA: 'd.',
        FxEmbedView.GALLERY: 'g.',
        FxEmbedView.TEXT_ONLY: 't.',
    }
    routes = generate_routes(
        "bsky.app",
        {
            "/profile/did:user_id/post/:id": None,
            "/profile/:username/post/:id": None,
    })


class SnapchatLink(EmbedEZLink):
    """Snapchat website."""

    id = 'snapchat'
    hypertext_label = 'Snapchat'
    routes = generate_routes(
        "snapchat.com",
        {
            "/p/:id1/:id2/:id3?": None,
            "/spotlight/:id": None,
            "/@:username/spotlight/:hash": None,
    })


class FacebookLink(GenericWebsiteLink):
    """Facebook website."""

    id = 'facebook'
    hypertext_label = 'Facebook'
    fix_domain = "facebed.seria.moe"
    fixer_name = "facebed"
    routes = generate_routes(
        "facebook.com",
        {
            "/:username/:type(posts|videos)/:slug?/:hash": None,
            "/share/:type(v|r|p)?/:hash": None,
            "/reel/:id": None,
            "/photo": ['fbid'],
            "/photo.php": ['fbid'],
            "/watch": ['v'],
            "/story.php": ['story_fbid', 'id'],
            "/permalink.php": ['story_fbid', 'id'],
            "/groups/:id/:type(posts|permalink)/:hash": None,
            "/groups/:id": ['multi_permalinks'],
    })


class PixivLink(GenericWebsiteLink):
    """Pixiv website."""

    id = 'pixiv'
    hypertext_label = 'Pixiv'
    fix_domain = "phixiv.net"
    fixer_name = "phixiv"
    routes = generate_routes(
        "pixiv.net",
        {
            "/member_illust.php": ['illust_id'],
            "/:lang?/artworks/:id": None,
            "/i/:id": None,
    })

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        fixed_url, fixed_hypertext = await super().get_fixed_url()
        if self.match.groupdict().get('anchor'):
            fixed_url += f"/{self.match['anchor']}"
        return fixed_url, fixed_hypertext

    async def get_original_url(self) -> tuple[str | None, str | None]:
        original_url, original_hypertext = await super().get_original_url()
        if self.match.groupdict().get('anchor'):
            original_url += f"#{self.match['anchor']}"
        return original_url, original_hypertext


class TwitchLink(GenericWebsiteLink):
    """Twitch website."""

    id = 'twitch'
    hypertext_label = 'Twitch'
    fix_domain = "fxtwitch.seria.moe"
    fixer_name = "fxtwitch"
    routes = generate_routes(
        "twitch.tv",
        {
            "/:username/clip/:id": None,
    })


class SpotifyLink(GenericWebsiteLink):
    """Spotify website."""

    id = 'spotify'
    hypertext_label = 'Spotify'
    fix_domain = "fxspotify.com"
    fixer_name = "fxspotify"
    routes = generate_routes(
        "spotify.com",
        {
            "/:lang?/track/:id": None,
    })


class DeviantArtLink(GenericWebsiteLink):
    """DeviantArt website."""

    id = 'deviantart'
    hypertext_label = 'DeviantArt'
    fix_domain = "fixdeviantart.com"
    fixer_name = "fixDeviantArt"
    routes = generate_routes(
        "deviantart.com",
        {
            "/:username/:media_type(art|journal)/:id": None,
    })


class NewgroundsLink(GenericWebsiteLink):
    """Newgrounds website."""

    id = 'newgrounds'
    hypertext_label = 'Newgrounds'
    fix_domain = 'fixnewgrounds.com'
    fixer_name = 'FixNewgrounds'
    routes = generate_routes(
        "newgrounds.com",
        {
            "/art/view/:username/:slug": None,
        })

    async def get_author_url(self) -> tuple[str | None, str | None]:
        if not 'username' in self.match.groupdict():
            return None, None
        username = self.match['username']
        user_link = f"https://{username}.newgrounds.com/"
        return user_link, username


class MastodonLink(GenericWebsiteLink):
    """Mastodon website."""

    id = 'mastodon'
    hypertext_label = 'Mastodon'
    fix_domain = "fxmas.to"
    fixer_name = "FxMastodon"
    routes = generate_routes(
        ["mastodon.social", "mstdn.jp", "mastodon.cloud", "mstdn.social", "mastodon.world", "mastodon.online", "mas.to", "techhub.social", "mastodon.uno", "infosec.exchange"],
        {
            "/@:username/:id": None,
    })

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        fixed_url = self.get_patched_url(self.fix_domain + r"/\g<domain>")
        return fixed_url, self.fixer_name


class TumblrLink(GenericWebsiteLink):
    """Tumblr website."""

    id = 'tumblr'
    hypertext_label = 'Tumblr'
    fix_domain = "tpmblr.com"
    fixer_name = "fxtumblr"
    routes = generate_routes(
        "tumblr.com",
        {
            "/post/:id/:slug?": None,
            "/:username/:id/:slug?": None,
    })

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        subdomain = ''
        if self.match['subdomain'] and self.match['subdomain'] != 'www':
            subdomain = r"\g<subdomain>."
        fixed_url = self.get_patched_url(self.fix_domain, subdomain)
        return fixed_url, self.fixer_name

    async def get_author_url(self) -> tuple[str | None, str | None]:
        username = self.match['username'] \
            if 'username' in self.match.groupdict() else self.match['subdomain']
        if not username or username == "www":
            return None, None
        user_link = f"https://{username}.tumblr.com"
        return user_link, username


class BiliBiliLink(GenericWebsiteLink):
    """BiliBili website."""

    id = 'bilibili'
    hypertext_label = 'BiliBili'
    fix_domain = "vxbilibili.com"
    fixer_name = "BiliFix"
    is_translation = True
    routes = generate_routes(
        ["bilibili.com", "b23.tv"],
        {
            "/:username?/video/:hash": ['p'],
            "/:id": None,
            "/bangumi/play/:id": None,
            "/bangumi/media/:id": None,
            "/bangumi/v2/media-index": ["media_id"],
            "/opus/:id": None,
            "/dynamic/:id": None,
            "/space/:id": None,
            "/detail/:id": None,
            "/m/detail/:id": None,
            "/cheese/play/:id": None,
            "/read/:id": None,
            "/detail.html": ["itemsId"],
            "/manga/detail/:id": None,
        })

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        subdomain = ""
        if self.match['subdomain'] and self.match['subdomain'] not in ('www', 'm'):
            subdomain = self.match['subdomain'] + '.'
        domain = "vx" + self.match['domain']
        if self.guild["bilibili_tr"]:
            domain += f"/{self.guild.lang}"
        fixed_url = self.get_patched_url(domain, subdomain)
        return fixed_url, self.fixer_name


class IFunnyLink(EmbedEZLink):
    """IFunny website."""

    id = 'ifunny'
    hypertext_label = 'IFunny'
    routes = generate_routes(
        "ifunny.co",
        {
            "/:media_type(video|picture|gif)/:id": None,
    })


class FurAffinityLink(GenericWebsiteLink):
    """FurAffinity website."""

    id = 'furaffinity'
    hypertext_label = 'Fur Affinity'
    fix_domain = "xfuraffinity.net"
    fixer_name = "xfuraffinity"
    routes = generate_routes(
        "furaffinity.net",
        {
            "/view/:id": None,
    })


class YouTubeLink(GenericWebsiteLink):
    """YouTube website."""

    id = 'youtube'
    hypertext_label = 'YouTube'
    fix_domain = "koutube.com"
    fixer_name = "Koutube"
    routes = generate_routes(
        ["youtube.com", "youtu.be"],
        {
            "/watch": ['v'],
            "/playlist": ['list'],
            "/shorts/:id": None,
            "/:id": None,
    })


class ImgurLink(EmbedEZLink):
    """Imgur website."""

    id = 'imgur'
    hypertext_label = 'Imgur'
    routes = generate_routes(
        "imgur.com",
        {
            "/gallery/:slug_hash": None,
            "/:hash": None,
        })


class LinkedinLink(GenericWebsiteLink):
    """Linkedin website."""

    id = 'linkedin'
    hypertext_label = 'LinkedIn'
    fix_domain = "embeds.now"
    fixer_name = "embeds.now"
    routes = generate_routes(
        ["linkedin.com", "lnkd.in"],
        {
            "/posts/:slug": None,
            "/feed/update/:id": None,
            "/p/:hash": None,
        })

    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        if self.match['domain'] == 'lnkd.in':
            subdomain = "ld."
        else:
            subdomain = "li."
        fixed_url = self.get_patched_url(self.fix_domain, subdomain)
        return fixed_url, self.fixer_name

class WeiboLink(EmbedEZLink):
    """Weibo website."""

    id = 'weibo'
    hypertext_label = 'Weibo'
    routes = generate_routes(
        ["weibo.com", "weibo.cn"],
        {
            "/:id/:hash": None,
        })


class XiaohongshuLink(EmbedEZLink):
    """Xiaohongshu website."""

    id = 'xiaohongshu'
    hypertext_label = 'Xiaohongshu'
    routes = generate_routes(
        "xiaohongshu.com",
        {
            "/explore/:id": ["xsec_token", "xsec_source"],
        })


class GelbooruLink(EmbedEZLink):
    """Every Gelbooru websites."""

    id = 'imageboards'
    is_translation = False
    routes = generate_routes(
        ["rule34.xxx", "gelbooru.com", "safebooru.org", "realbooru.com", "hypnohub.net", "xbooru.com", "tbib.org"],
        {
            "/index.php": ['page', 's', 'id'],
        })

    @property
    def hypertext_label(self):
        domain = self.match['domain']
        if domain == "rule34.xxx":
            return "Rule34.xxx"
        return domain.split('.')[0].capitalize() if domain else "Gelbooru"


class DanbooruLink(EmbedEZLink):
    """Every Danbooru websites."""

    id = 'imageboards'
    is_translation = False
    hypertext_label = 'Danbooru'
    routes = generate_routes(
        ["danbooru.donmai.us"],
        {
            "/posts/:id": None,
        })

class E621ngLink(EmbedEZLink):
    """Every e621ng websites."""

    id = 'imageboards'
    is_translation = False
    routes = generate_routes(
        ["e621.net", "e926.net"],
        {
            "/posts/:id": None,
        })

    @property
    def hypertext_label(self):
        domain = self.match['domain']
        return domain.split('.')[0].capitalize() if domain else "e621"


class MoebooruLink(EmbedEZLink):
    """Every Moebooru websites."""

    id = 'imageboards'
    is_translation = False
    routes = generate_routes(
        ["konachan.com", "konachan.net", "yande.re"],
        {
            "/post/show/:id/:slug?": None,
        })

    @property
    def hypertext_label(self):
        domain = self.match['domain']
        if domain == "yande.re":
            return "Yande.re"
        return domain.split('.')[0].capitalize() if domain else "Moebooru"


class PhilomenaLink(EmbedEZLink):
    """Every Philomena websites."""

    id = 'imageboards'
    is_translation = False
    hypertext_label = "Derpibooru"
    routes = generate_routes(
        ["derpibooru.org"],
        {
            "/images/:id": None,
        })


class ShimieLink(EmbedEZLink):
    """Every Shimie websites."""

    id = 'imageboards'
    is_translation = False
    hypertext_label = "Rule34"
    routes = generate_routes(
        ["rule34.paheal.net"],
        {
            "/post/view/:id": None,
        })


class PinterestLink(EmbedEZLink):
    """Pinterest website."""

    id = 'pinterest'
    hypertext_label = 'Pinterest'
    routes = generate_routes(
        ["pinterest.com", "pin.it"],
        {
            "/pin/:id": None,
            "/:hash": None,
    })


def match_custom_website(custom_websites: Iterable[CustomWebsite], url: str) -> tuple[CustomWebsite, str] | None:
    """
    Find the custom website a URL belongs to.

    The most specific domain wins, so an exact entry (`m.example.com`) takes precedence over a parent domain
    matching its subdomains (`example.com`).

    :param custom_websites: the custom websites of the guild
    :param url: the URL to check
    :return: the matching website and the path of the URL (without the leading slash), or None
    """

    for website in sorted(custom_websites, key=lambda w: len(w.domain), reverse=True):
        if not website.match_subdomains:
            if match := re.fullmatch(fr"https?://(?:www\.)?{re.escape(website.domain)}/(.+)", url, re.IGNORECASE):
                return website, match[1]
            continue
        # A fixer can be a subdomain of the website it fixes: a link to it is already fixed
        if re.match(fr"https?://{re.escape(website.fix_domain)}(?:/|$)", url, re.IGNORECASE):
            continue
        if match := re.fullmatch(fr"https?://(?:[\w-]+\.)*{re.escape(website.domain)}/(.+)", url, re.IGNORECASE):
            return website, match[1]
    return None


class CustomLink(WebsiteLink):
    """Custom website."""

    id = 'custom'

    def __init__(self, guild: Guild, url: str, spoiler: bool = False) -> None:
        super().__init__(guild, url, spoiler)
        self.fixed_link: str | None = None
        self.hypertext_label: str | None = None
        self.fixer_domain: str | None = None

        if website_and_path := match_custom_website(guild.custom_websites, self.url):
            website, path = website_and_path
            self.fixed_link = f"https://{website.fix_domain}/{path}"
            self.hypertext_label = website.name
            self.fixer_domain = website.fix_domain

    def is_valid(self) -> bool:
        return self.fixed_link is not None

    @call_if_valid
    async def get_fixed_url(self) -> tuple[str | None, str | None]:
        if not self.fixed_link:
            return None, None
        fixer_name = self.fixer_domain
        fixer_name = fixer_name.split("/")[0]
        fixer_elements = fixer_name.split(".")
        if len(fixer_elements) > 1:
            fixer_name = ".".join(fixer_elements[:-1])
        else:
            fixer_name = fixer_elements[0]
        fixer_name = fixer_name.capitalize()
        return self.fixed_link, fixer_name

    @call_if_valid
    async def get_author_url(self) -> tuple[str | None, str | None]:
        return None, None

    @call_if_valid
    async def get_original_url(self) -> tuple[str | None, str | None]:
        return self.url, self.hypertext_label


websites: list[Type[WebsiteLink]] = [
    TwitterLink,
    InstagramLink,
    TikTokLink,
    RedditLink,
    ThreadsLink,
    BlueskyLink,
    SnapchatLink,
    FacebookLink,
    PinterestLink,
    PixivLink,
    TwitchLink,
    SpotifyLink,
    DeviantArtLink,
    NewgroundsLink,
    MastodonLink,
    TumblrLink,
    BiliBiliLink,
    IFunnyLink,
    YouTubeLink,
    ImgurLink,
    LinkedinLink,
    WeiboLink,
    XiaohongshuLink,
    FurAffinityLink,
    GelbooruLink,
    DanbooruLink,
    E621ngLink,
    MoebooruLink,
    PhilomenaLink,
    ShimieLink,
    CustomLink
]
