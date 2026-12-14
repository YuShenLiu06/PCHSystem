from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    postgres_user: str = "pch"
    postgres_password: str = ""
    postgres_db: str = "pchsystem"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    jwt_secret: str = ""
    jwt_access_ttl_seconds: int = 3600
    jwt_refresh_ttl_seconds: int = 604800

    auth_token_ttl_seconds: int = 600
    auth_token_rate_limit_seconds: int = 30

    # 密码登录限频（/auth/login；bcrypt 慢哈希 + 双维度滑窗防爆破/撞库）
    login_rate_limit_window_seconds: int = 300
    login_rate_limit_max_per_ip: int = 20        # 单 IP 窗口内总尝试上限（防撞库扫号）
    login_rate_limit_max_per_credential: int = 5  # 单用户名窗口内尝试上限（防针对爆破）

    # 绑定短码 TTL（秒，默认 10 分钟）
    bind_token_ttl_seconds: int = 600

    # 密码策略
    password_min_length: int = 8
    password_max_length: int = 128

    # 用户名策略
    username_min_length: int = 3
    username_max_length: int = 32

    mcdr_service_token: str = ""
    web_base_url: str = "http://localhost:5173"
    # web 可达性探测地址：后端与 web 同 compose 网络时探服务名（如 http://web）最可靠——
    # web_base_url 是面向玩家浏览器的地址（常含 localhost），后端/插件在容器内探它会命中
    # 容器自身（误报不可达）。空 = 不探，/info 的 web_online=null，插件回退自探 web_base_url。
    web_probe_url: str = ""

    # admin 面板托管账号（积分管理等 /admin 页面登录用，R-11 经 .env 注入）：
    # 启动时经 lifespan 幂等同步为 DB 中 role=owner 的 WebAccount（无绑定玩家，
    # 与所有 sheet owner 平级）。两者均非空才启用；未配置 = 静默跳过（不做
    # fail-fast，不影响未启用面板的部署与测试）。env 是该账号密码权威源，修改需重启。
    admin_username: str = ""
    admin_password: str = ""

    # 投影解析：上传字节上限（默认 50MB）
    litematic_max_upload_bytes: int = 50 * 1024 * 1024
    # .nbt(Create 蓝图 / structure) 解析：上传字节上限（默认 50MB）
    nbt_max_upload_bytes: int = 50 * 1024 * 1024

    # 批量解析 POST /parsing/batch：文件数上限（默认 10）与总字节上限（默认 100MB，
    # 独立于单文件 50MB 上限的二次护栏——整请求所有文件字节之和的上限）。
    parsing_batch_max_files: int = 10
    parsing_batch_total_max_bytes: int = 100 * 1024 * 1024

    # 归档根目录绝对路径（迁移 0009 sheet 三阶段生命周期的 archived 产物落盘位置）。
    # 空串 = 未配置：归档端点返 503，不启动 fail-fast 避免阻塞其他端点（计划 §归档服务 config）。
    archive_root: str = ""
    # 全服世界地图瓦片磁盘根目录（迁移 0025 worldmap；独立于 ARCHIVE_ROOT，绝不混入 wiki 归档）。
    # 空串 = 未配置：瓦片读写/渲染端点返 503，不阻断服务启动。
    map_data_root: str = ""
    # 可选：Minecraft 服务端世界存档根目录（含 region/*.mca、DIM-1/region/*.mca、DIM1/region/*.mca）。
    # 后端从该目录只读解析已点亮区块的 2D 表面并生成瓦片；空串 = 未挂世界目录。
    mc_world_root: str = ""
    # 可选：Minecraft 服务端 mods/ 只读目录（遇到未知模组方块时按需从对应 JAR 提取顶面贴图平均色，
    # 结果持久化到 MAP_DATA_ROOT/block_colors.json；空串 = 不扫描 JAR）。
    mc_mods_root: str = ""
    # 全服世界地图运行时默认开关（system.settings worldmap.* 无值时回退）：
    worldmap_sync_enabled: bool = True
    worldmap_auto_render_enabled: bool = True
    worldmap_refresh_interval_seconds: int = 300
    worldmap_max_chunks_per_sync: int = 2048
    worldmap_enable_pixel_delta: bool = True
    worldmap_version_retention_count: int = 20
    worldmap_version_retention_days: int = 30
    worldmap_gc_interval_hours: int = 24
    # Rust 使用最多 64 条线程，Python 最多 8 个进程，均受渲染 CPU 预算限制
    worldmap_render_workers: int = 0
    worldmap_api_reserved_cpus: int = Field(default=2, ge=2)
    # Linux CPU 列表，游戏服所在物理核的所有 SMT 线程都排除
    worldmap_cpu_exclude: str = ""
    # 渲染引擎默认策略：auto（优先 Rust 二进制，缺失自动回退 Python）/ rust / python
    worldmap_render_engine: str = "auto"
    # 可选：显式指定 pch-anvil-render 二进制绝对路径；空串 = 自动探测 PATH 与开发构建目录
    worldmap_rust_bin: str = ""
    # 可选：仅加载静态 TemplateSection 覆盖文案（产品/运营改 header/footer 不动代码）。
    # 空串 = 不加载；目录不存在时 loader 静默返空。
    markdown_fragments_dir: str = ""

    # wiki 内容 git 仓（独立部署；后端把归档推送过去，wiki.js 双向同步）。空 = 未配置，
    # publisher 不推（R-8 重写后：归档 DB 成功即生效，wiki 同步为可选 best-effort 副产物）。
    wiki_git_remote_url: str = ""
    wiki_git_branch: str = "main"
    wiki_git_token: str = ""  # R-11：经 .env 注入，不进代码库
    wiki_git_author_name: str = "PCHSystem"
    wiki_git_author_email: str = "pchsystem@local"

    # 施工进度上报层（construction-progress.md）：system.settings ``construction.*``
    # 键的 **DB 无值回退默认**。运行时由 Web 管理面板经
    # ``PATCH /v1/construction/settings`` 改（即时生效，不改代码）；DB 有值时以 DB 为准。
    construction_allow_client_mods: bool = True
    construction_official_tracker_enabled: bool = True
    construction_allow_server_mods: bool = True
    construction_report_interval_seconds: int = 30  # 追踪器 flush 频率（C-5）
    construction_anti_cheat_threshold: int | None = None  # None = 不限（轻度告警阈值，占位）
    # 玩家同时最多活跃加入 1 个施工项目（DB partial unique index 永远生效；此开关仅控制
    # repo ``join_construction`` 在冲突时的行为：True → manual 抛 409 / auto silent skip，
    # False → 自动切换到新 sheet）。第三方/mod 源 ``POST /report`` 零 project 校验不变。
    construction_enforce_single_construction: bool = True

    @field_validator("mcdr_service_token")
    @classmethod
    def _mcdr_service_token_non_empty(cls, v: str) -> str:
        """H-1'：service-token 是 MCDR 代玩家写的唯一共享密钥，空串 = 完全开放，
        启动即 fail-fast（R-11 经环境注入，绝不硬编码、不留默认空）。
        """
        if not v or not v.strip():
            raise ValueError(
                "MCDR_SERVICE_TOKEN must be set to a non-empty value "
                "(service-token 代理写通道的共享密钥，禁止空)"
            )
        return v

    @property
    def admin_account_configured(self) -> bool:
        """admin 托管账号已配置（ADMIN_USERNAME / ADMIN_PASSWORD 均非空）。"""
        return bool(self.admin_username.strip()) and bool(self.admin_password)

    @property
    def postgres_dsn(self) -> str:
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def postgres_dsn_sync(self) -> str:
        return (
            f"postgresql+psycopg2://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


def get_settings() -> Settings:
    return Settings()
