from main import build_parser


def test_cli_init_command():
    parser = build_parser()
    args = parser.parse_args(["init"])
    assert args.command == "init"


def test_cli_add_task():
    parser = build_parser()
    args = parser.parse_args(["add-task", "https://example.com/movie"])
    assert args.command == "add-task"
    assert args.url == "https://example.com/movie"
    assert args.type == "auto"


def test_cli_crawl():
    parser = build_parser()
    args = parser.parse_args(["crawl", "--limit", "2", "--category", "hollywood"])
    assert args.limit == 2
    assert args.category == "hollywood"


def test_cli_export():
    parser = build_parser()
    args = parser.parse_args(["export", "--output", "out.json"])
    assert args.output == "out.json"


def test_cli_shorten():
    parser = build_parser()
    args = parser.parse_args(["shorten", "https://example.com/very/long/url"])
    assert args.command == "shorten"
    assert args.provider == "auto"
