.PHONY: token deploy logs down test

# 生成一把钥匙（管理员钥匙或数据库密码都可用）
token:
	@python3 -c "import secrets; print('ld_' + secrets.token_hex(24))"

# 首次：cp .env.example .env && make token && vi .env && make deploy
deploy:
	docker compose up -d --build

logs:
	docker compose logs -f app

down:
	docker compose down

# 本机开发测试：需要 Python 3.12+，用 pgserver 起一个内嵌 Postgres
test:
	python3 -m pip install -r requirements.txt pgserver pytest httpx
	python3 -m pytest tests -q
