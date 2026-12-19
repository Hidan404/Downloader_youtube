import json
import re
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class ComprehensiveLinkExtractor:
    """
    Extracts all links from HTML pages including:
    - Anchor tags (a, area)
    - Image sources (img src, data-* attributes)
    - Video/audio sources (video source, audio source)
    - CSS background images
    - JavaScript URLs
    - Meta tags (og:image, etc.)
    - Data attributes containing URLs
    """
    
    def __init__(self, base_url, max_depth=2, max_workers=10, timeout=15, 
                 respect_robots=True, output_file='links.json'):
        self.base_url = base_url.rstrip('/')
        self.max_depth = max_depth
        self.max_workers = max_workers
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.output_file = output_file
        
        self.visited_pages = set()
        self.all_links = {}  # url -> metadata
        self.domain = urlparse(base_url).netloc
        self.robots_parser = None
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
            'Accept-Language': 'en-US,en;q=0.5'
        })
        
        if self.respect_robots:
            self._init_robots_parser()
    
    def _init_robots_parser(self):
        try:
            robots_url = f"{self.base_url}/robots.txt"
            response = self.session.get(robots_url, timeout=self.timeout)
            if response.status_code == 200:
                import urllib.robotparser
                self.robots_parser = urllib.robotparser.RobotFileParser()
                self.robots_parser.parse(response.text.splitlines())
                logger.info("Robots.txt loaded successfully")
        except Exception as e:
            logger.warning(f"Could not fetch robots.txt: {e}")
    
    def _is_allowed(self, url):
        if not self.respect_robots or not self.robots_parser:
            return True
        try:
            return self.robots_parser.can_fetch(self.session.headers['User-Agent'], url)
        except:
            return True
    
    def _is_same_domain(self, url):
        try:
            parsed = urlparse(url)
            return parsed.netloc == self.domain or parsed.netloc.endswith(f'.{self.domain}')
        except:
            return False
    
    def _is_valid_url(self, url):
        """Validate if string is a valid URL"""
        if not url or not isinstance(url, str):
            return False
        url = url.strip()
        if not url:
            return False
        # Check if it looks like a URL
        if not re.match(r'^https?://', url, re.IGNORECASE):
            return False
        try:
            parsed = urlparse(url)
            return bool(parsed.netloc)
        except:
            return False
    
    def _normalize_url(self, url):
        """Normalize URL by removing fragments and trailing slashes"""
        url = url.strip().split('#')[0]
        if url.endswith('/') and url.count('/') > 3:
            url = url.rstrip('/')
        return url
    
    def _extract_urls_from_text(self, text):
        """Extract URLs from raw text using regex"""
        if not text:
            return []
        # Find all http/https URLs
        urls = re.findall(r'https?://[^\s"\'<>()\[\]{}|\\^;`]+', text)
        # Clean up URLs
        cleaned = []
        for url in urls:
            # Remove trailing punctuation
            url = url.rstrip('.,;:!?')
            if self._is_valid_url(url):
                cleaned.append(self._normalize_url(url))
        return cleaned
    
    def extract_all_links(self, html, current_url, page_depth=0):
        """Extract all possible links from HTML content"""
        links = {}
        soup = BeautifulSoup(html, 'html.parser')
        
        # 1. Anchor tags (a, area)
        for tag in soup.find_all(['a', 'area'], href=True):
            href = tag.get('href', '').strip()
            if href and not href.startswith(('javascript:', 'mailto:', 'tel:', 'data:')):
                absolute_url = urljoin(current_url, href)
                if self._is_valid_url(absolute_url):
                    link_url = self._normalize_url(absolute_url)
                    links[link_url] = {
                        'type': 'anchor',
                        'source_tag': tag.name,
                        'attributes': {k: v for k, v in tag.attrs.items() if k in ['href', 'title', 'rel', 'class', 'id']},
                        'parent_url': current_url,
                        'depth': page_depth
                    }
        
        # 2. Image sources
        for img in soup.find_all('img'):
            # Main src
            src = img.get('src', '').strip()
            if src:
                absolute_url = urljoin(current_url, src)
                if self._is_valid_url(absolute_url):
                    link_url = self._normalize_url(absolute_url)
                    links[link_url] = {
                        'type': 'image',
                        'source_tag': 'img',
                        'attributes': {k: v for k, v in img.attrs.items() if k in ['src', 'alt', 'id', 'class', 'width', 'height']},
                        'parent_url': current_url,
                        'depth': page_depth
                    }
            
            # Data attributes that might contain URLs
            for attr_name, attr_value in img.attrs.items():
                if attr_name.startswith('data-') and isinstance(attr_value, str):
                    if self._is_valid_url(attr_value):
                        link_url = self._normalize_url(attr_value)
                        links[link_url] = {
                            'type': 'image_data',
                            'source_tag': 'img',
                            'attributes': {'data_attribute': attr_name, 'id': img.get('id', ''), 'class': img.get('class', '')},
                            'parent_url': current_url,
                            'depth': page_depth
                        }
        
        # 3. Video and audio sources
        for media_tag in soup.find_all(['video', 'audio']):
            # src attribute
            src = media_tag.get('src', '').strip()
            if src:
                absolute_url = urljoin(current_url, src)
                if self._is_valid_url(absolute_url):
                    link_url = self._normalize_url(absolute_url)
                    links[link_url] = {
                        'type': 'media',
                        'source_tag': media_tag.name,
                        'attributes': {k: v for k, v in media_tag.attrs.items() if k in ['src', 'id', 'class']},
                        'parent_url': current_url,
                        'depth': page_depth
                    }
            
            # Source child tags
            for source in media_tag.find_all('source'):
                src = source.get('src', '').strip()
                if src:
                    absolute_url = urljoin(current_url, src)
                    if self._is_valid_url(absolute_url):
                        link_url = self._normalize_url(absolute_url)
                        links[link_url] = {
                            'type': 'media_source',
                            'source_tag': 'source',
                            'attributes': {'type': source.get('type', ''), 'id': source.get('id', ''), 'class': source.get('class', '')},
                            'parent_url': current_url,
                            'depth': page_depth
                        }
        
        # 4. Meta tags (og:image, etc.)
        for meta in soup.find_all('meta'):
            property_ = meta.get('property', '') or meta.get('name', '')
            content = meta.get('content', '').strip()
            if content and self._is_valid_url(content):
                link_url = self._normalize_url(content)
                links[link_url] = {
                    'type': 'meta',
                    'source_tag': 'meta',
                    'attributes': {'property': property_, 'name': meta.get('name', '')},
                    'parent_url': current_url,
                    'depth': page_depth
                }
        
        # 5. CSS background images and URLs in style attributes
        for tag in soup.find_all(style=True):
            style = tag['style']
            urls = re.findall(r'url\(([^)]+)\)', style)
            for url_match in urls:
                url = url_match.strip('\'"')
                if url:
                    absolute_url = urljoin(current_url, url)
                    if self._is_valid_url(absolute_url):
                        link_url = self._normalize_url(absolute_url)
                        links[link_url] = {
                            'type': 'css_background',
                            'source_tag': tag.name,
                            'attributes': {'id': tag.get('id', ''), 'class': tag.get('class', '')},
                            'parent_url': current_url,
                            'depth': page_depth
                        }
        
        # 6. Inline styles in <style> tags
        for style_tag in soup.find_all('style'):
            if style_tag.string:
                urls = re.findall(r'url\(([^)]+)\)', style_tag.string)
                for url_match in urls:
                    url = url_match.strip('\'"')
                    if url:
                        absolute_url = urljoin(current_url, url)
                        if self._is_valid_url(absolute_url):
                            link_url = self._normalize_url(absolute_url)
                            links[link_url] = {
                                'type': 'css_style_tag',
                                'source_tag': 'style',
                                'attributes': {},
                                'parent_url': current_url,
                                'depth': page_depth
                            }
        
        # 7. Script tags - extract URLs from JavaScript
        for script in soup.find_all('script'):
            if script.string:
                urls = self._extract_urls_from_text(script.string)
                for url in urls:
                    links[url] = {
                        'type': 'javascript',
                        'source_tag': 'script',
                        'attributes': {'type': script.get('type', 'text/javascript')},
                        'parent_url': current_url,
                        'depth': page_depth
                    }
        
        # 8. All elements with data-* attributes containing URLs
        for tag in soup.find_all(attrs=True):
            for attr_name, attr_value in tag.attrs.items():
                if attr_name.startswith('data-') and isinstance(attr_value, str):
                    if self._is_valid_url(attr_value):
                        link_url = self._normalize_url(attr_value)
                        if link_url not in links:
                            links[link_url] = {
                                'type': 'data_attribute',
                                'source_tag': tag.name,
                                'attributes': {
                                    'data_attribute': attr_name,
                                    'id': tag.get('id', ''),
                                    'class': tag.get('class', '')
                                },
                                'parent_url': current_url,
                                'depth': page_depth
                            }
        
        # 9. Extract URLs from raw HTML (catch anything missed)
        raw_urls = self._extract_urls_from_text(html)
        for url in raw_urls:
            if url not in links:
                links[url] = {
                    'type': 'raw_html',
                    'source_tag': 'unknown',
                    'attributes': {},
                    'parent_url': current_url,
                    'depth': page_depth
                }
        
        return links
    
    def fetch_page(self, url, page_depth=0):
        """Fetch a page and extract all links"""
        if url in self.visited_pages:
            return {}
        
        self.visited_pages.add(url)
        
        if not self._is_allowed(url):
            logger.debug(f"Blocked by robots.txt: {url}")
            return {}
        
        try:
            response = self.session.get(url, timeout=self.timeout, allow_redirects=True)
            response.raise_for_status()
            
            content_type = response.headers.get('Content-Type', '')
            if 'text/html' not in content_type:
                logger.debug(f"Non-HTML content: {url} ({content_type})")
                return {}
            
            links = self.extract_all_links(response.text, url, page_depth)
            logger.info(f"Extracted {len(links)} links from {url}")
            return links
        
        except requests.exceptions.RequestException as e:
            logger.warning(f"Error fetching {url}: {e}")
            return {}
        except Exception as e:
            logger.error(f"Unexpected error processing {url}: {e}")
            return {}
    
    def crawl(self):
        """Crawl the website and extract all links"""
        logger.info(f"Starting crawl of {self.base_url} (max depth: {self.max_depth})")
        
        # Phase 1: BFS to discover pages
        queue = [(self.base_url, 0)]
        pages_to_process = []
        
        while queue:
            url, depth = queue.pop(0)
            
            if depth > self.max_depth:
                continue
            
            links = self.fetch_page(url, depth)
            
            # Add page's links to our collection
            for link_url, metadata in links.items():
                if link_url not in self.all_links:
                    self.all_links[link_url] = metadata
            
            # Add same-domain links to queue for further crawling
            if depth < self.max_depth:
                for link_url in links.keys():
                    if self._is_same_domain(link_url) and link_url not in self.visited_pages:
                        queue.append((link_url, depth + 1))
        
        # Phase 2: Parallel extraction from all discovered pages
        unique_pages = list(self.visited_pages)
        logger.info(f"Processing {len(unique_pages)} unique pages in parallel...")
        
        def process_page(args):
            url, depth = args
            return url, self.fetch_page(url, depth)
        
        tasks = [(url, self.max_depth) for url in unique_pages]
        
        with ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            futures = {executor.submit(process_page, task): task[0] for task in tasks}
            
            for future in as_completed(futures):
                url, links = future.result()
                for link_url, metadata in links.items():
                    if link_url not in self.all_links:
                        self.all_links[link_url] = metadata
        
        # Save results
        self._save_results()
        
        logger.info(f"Crawl complete. Found {len(self.all_links)} unique links.")
        return self.all_links
    
    def _save_results(self):
        """Save extracted links to JSON file"""
        # Organize by type
        links_by_type = {}
        for url, metadata in self.all_links.items():
            link_type = metadata['type']
            if link_type not in links_by_type:
                links_by_type[link_type] = []
            links_by_type[link_type].append({
                'url': url,
                **metadata
            })
        
        # Sort each type
        for link_type in links_by_type:
            links_by_type[link_type].sort(key=lambda x: x['url'])
        
        # Prepare final structure
        result = {
            'source_url': self.base_url,
            'total_links': len(self.all_links),
            'pages_crawled': len(self.visited_pages),
            'links_by_type': links_by_type,
            'all_links': sorted(self.all_links.keys())
        }
        
        # Write to file
        try:
            with open(self.output_file, 'w', encoding='utf-8') as f:
                json.dump(result, f, indent=2, ensure_ascii=False)
            logger.info(f"Results saved to {self.output_file}")
        except Exception as e:
            logger.error(f"Error saving results: {e}")
    
    def get_links_by_type(self):
        """Get links organized by type"""
        links_by_type = {}
        for url, metadata in self.all_links.items():
            link_type = metadata['type']
            if link_type not in links_by_type:
                links_by_type[link_type] = []
            links_by_type[link_type].append(url)
        return links_by_type

def extract_links(url, max_depth=2, max_workers=10, output_file='links.json'):
    """
    Main function to extract all links from a website
    
    Args:
        url: Base URL to start crawling
        max_depth: Maximum crawl depth
        max_workers: Number of parallel workers
        output_file: Output JSON file path
    
    Returns:
        Dictionary of all extracted links
    """
    extractor = ComprehensiveLinkExtractor(
        base_url=url,
        max_depth=max_depth,
        max_workers=max_workers,
        output_file=output_file
    )
    return extractor.crawl()

if __name__ == '__main__':
    # Example usage
    target_url = 'https://xvideos.com'
    output = 'xvideos_links.json'
    
    print(f"Extracting links from {target_url}")
    print(f"Output will be saved to {output}")
    print("-" * 60)
    
    links = extract_links(
        url=target_url,
        max_depth=2,
        max_workers=15,
        output_file=output
    )
    
    print(f"\nTotal unique links found: {len(links)}")
    print(f"Pages crawled: {len(set(link['parent_url'] for link in links.values()))}")
    
    # Show breakdown by type
    links_by_type = {}
    for url, metadata in links.items():
        link_type = metadata['type']
        if link_type not in links_by_type: