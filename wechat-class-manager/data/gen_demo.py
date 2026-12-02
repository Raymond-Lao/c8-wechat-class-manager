"""Generate a de-identified replay corpus for the Elite20 class group.

Why this exists
---------------
Layer 1 needs a WeChat group.  A real export cannot be committed to a repository
(it contains classmates' personal data, and the WeChat ToS forbids redistribution),
so the repository ships a *replay corpus* with the same shape as a real export:
same schema, same naming conventions, same messy mix of chatter / questions /
submissions — and, critically, ground-truth intent labels so the Layer 2 classifier
can be *scored* rather than eyeballed.

Everything is deterministic (fixed seed + fixed clock), so `python data/gen_demo.py`
reproduces byte-identical output and the numbers in docs/VERIFICATION.md can be
re-checked by anyone.

The corpus is never presented as real usage data.  See docs/DATA.md for the privacy
substitution rule and the exact steps to plug in a real export.

Timeline (drives the alert engine's "now")
------------------------------------------
    START  2026-10-19 (Mon)   course kickoff
    NOW    2026-12-01 (Tue)   snapshot: C1–C6 finished, C7 in flight, C8 announced
"""

from __future__ import annotations

import json
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from wcm.config import Config  # noqa: E402
from wcm.util import CST, write_json, write_jsonl  # noqa: E402

SEED = 20261019
START = datetime(2026, 10, 19, 8, 0, tzinfo=CST)
NOW = datetime(2026, 12, 1, 23, 30, tzinfo=CST)
COMPLETED = ["C1", "C2", "C3", "C4", "C5", "C6"]
IN_FLIGHT = "C7"
UPCOMING = "C8"

HOURS = [8, 9, 10, 10, 11, 12, 13, 14, 15, 16, 19, 20, 20, 21, 21, 22, 22, 23]

# Students who go quiet part-way through the term (the alert engine must find them).
SILENT_AFTER = {"S17": datetime(2026, 11, 10, tzinfo=CST), "S15": datetime(2026, 10, 30, tzinfo=CST)}
SILENT_SINCE_START = {"S20"}

# Who hands in which challenge.  Deliberately incomplete: the missing-list query and
# the completion-rate alert need something true to report.
SUBMIT_PLAN = {
    "C1": ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10",
           "S11", "S12", "S13", "S14", "S16", "S18", "S19"],
    "C2": ["S01", "S02", "S03", "S04", "S05", "S06", "S08", "S09", "S10", "S11",
           "S12", "S13", "S14", "S16", "S18"],
    "C3": ["S01", "S02", "S03", "S04", "S05", "S07", "S08", "S09", "S10", "S11",
           "S12", "S13", "S14", "S16", "S17", "S18", "S19"],
    "C4": ["S01", "S02", "S03", "S04", "S05", "S06", "S08", "S09", "S10", "S11",
           "S12", "S13", "S16", "S18"],
    "C5": ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10",
           "S11", "S12", "S13", "S14", "S16", "S18"],
    "C6": ["S01", "S02", "S03", "S04", "S05", "S06", "S07", "S08", "S09", "S10",
           "S11", "S12", "S13"],
    "C7": ["S02", "S03", "S05", "S08"],
}

# Students who hand in only part of the required bundle — exercises the completeness check.
PARTIAL = {
    ("S02", "C2"): ["产出"],
    ("S05", "C4"): ["产出"],
    ("S09", "C5"): ["产出", "AI日志"],
    ("S11", "C6"): ["产出"],
    ("S13", "C6"): ["产出", "AI日志"],
    ("S04", "C7"): ["产出"],
}

# Every question below is paired with an answer that actually answers *it*.
# Q&A capture is the headline feature of this project, so the corpus has to show that
# the pairing is sensible — a generator that answers "what is APA format?" with
# "here is a link to a scraper" would flatter the extractor while proving nothing.
QUESTION_BANK = {
    "C1": [
        ("C1 的译文需要用双语对照吗？还是只要中文？",
         ["双语对照更清楚：左边原文右边译文，老师看的时候不用来回翻。只交中文也行，但对照版更容易看出你哪里做了取舍。"]),
        ("请问 C1 里专有名词的术语表要单独出一份文件吗？",
         ["单独出一份更稳妥，命名成 姓名_C1_术语表.md，和译文一起交。"]),
        ("C1 翻译的字数有下限吗，我选的原文只有 800 词会不会太少？",
         ["800 词够了，评分看的是准确度和术语一致性，不是字数。原文太短反而不好体现难点。"]),
        ("有人知道 C1 参考文献格式是 APA 还是 GB/T 7714 吗？",
         ["课程统一用 APA 7，文末 References 按作者字母序排。"]),
        ("C1 的原文可以选技术文档吗，还是必须是论文？",
         ["技术文档可以，但要有明确作者和发布方，方便核对原文。"]),
    ],
    "C2": [
        ("C2 的 abstract 要写多少字？150 还是 250？",
         ["150–200 词之间，重点是四句话：问题、方法、结果、意义。"]),
        ("请问论文里引用的文献必须是近五年的吗？",
         ["不强制，但近五年要占一半以上，经典文献可以留 2–3 篇。"]),
        ("C2 的综述部分可以复用 C1 的术语表吗？",
         ["可以复用术语，但要重写句子；直接贴 C1 的段落会被判重复。"]),
        ("问一下，C2 的评分里 methodology 占比多少？",
         ["methodology 30%，结果 25%，写作 25%，引用规范 20%。"]),
        ("C2 需要用 LaTeX 排版吗，Word 行不行？",
         ["Word 完全没问题，格式看的是结构是否规范，不是工具。"]),
    ],
    "C3": [
        ("C3 群内参与是怎么算分的？发言条数还是质量？",
         ["质量为主：有效发言（提问、回答、有信息量的讨论）计分，纯表情和刷屏不计。"]),
        ("请问 C3 要求每周至少几次有效发言？",
         ["每周 3 次有效发言是及格线，超过按质量加权。"]),
        ("C3 的 quality 评分是助教手动打还是有工具？",
         ["助教抽样 + 工具统计，工具只统计结构指标，语义质量还是人看。"]),
        ("C3 只潜水不发言是不是就没分了？",
         ["潜水拿不到参与分，但可以补：把这一周的问题整理成 FAQ 发群，也算参与。"]),
    ],
    "C4": [
        ("C4 的 SKILL.md 有模板吗？frontmatter 里必须写什么字段？",
         ["有模板，在群文件《SKILL.md 模板》。frontmatter 至少写 name 和 description，description 里要包含触发词。"]),
        ("请问 C4 分享的技能必须是自己写的代码吗，可以封装开源项目吗？",
         ["可以封装开源项目，但要在 拿来说明 里写清楚你封装了什么、改了什么，不能只贴链接。"]),
        ("C4 需要现场演示吗，还是交文档就行？",
         ["交文档 + 一段 2 分钟的录屏即可，录屏要能看到技能被真正调用。"]),
        ("SKILL.md 里的 triggers 怎么写才能被 Claude Code 正确识别？",
         ["把用户会说的自然语言写进 description，别只写关键词堆砌，模型是按语义匹配的。"]),
        ("C4 的技能可以被别人直接拿去用吗，需要打包成什么格式？",
         ["目录 + SKILL.md 就能被识别，不需要打包；如果带依赖，写清楚安装步骤。"]),
    ],
    "C5": [
        ("C5 的仓库必须 public 吗？private 能不能提交？",
         ["private 也行，但必须把老师加成 collaborator，否则验证人打不开就等于没交。"]),
        ("请问 GitHub 那边 README 里要不要写 license？",
         ["建议写，MIT 最省事；没有 license 别人默认不能复用你的代码。"]),
        ("C5 的 commit 记录老师能看到吗，还是只看仓库链接？",
         ["看 commit 记录，主要看是不是渐进提交，一次性灌进去的会被问。"]),
        ("git push 报错 rejected non-fast-forward 怎么解决？",
         ["先 git pull --rebase 再 push；如果是多人协作，先确认没人在同一个分支上改。"]),
        ("GitHub 的 issue 模板要自己做吗？",
         ["不用，但建议开 2–3 个 issue 记录已知问题和后续计划，能体现协作过程。"]),
    ],
    "C6": [
        ("C6 的 Web App 部署到哪里？学校服务器还是公网？",
         ["公网优先，Vercel/Render 都行；学校服务器需要开端口，流程较慢。"]),
        ("请问 C6 一定要有域名吗，用 IP 访问算不算上线？",
         ["IP 访问算上线，但要能稳定打开；域名是加分项不是必需项。"]),
        ("C6 前端用 React 还是纯 HTML 都可以吗？",
         ["都可以，评分看的是能不能用、有没有真实数据，不看框架。"]),
        ("部署到 Vercel 之后国内访问很慢，有什么替代方案？",
         ["可以换 Cloudflare Pages，或者用国内服务器 + 备案域名；先测速再决定。"]),
        ("C6 需要做登录吗，还是静态页面也算？",
         ["静态页面算交付，但没有写操作的话价值有限，至少加一个表单。"]),
    ],
    "C7": [
        ("C7 的公众号文章需要多少阅读量才算达标？",
         ["没有硬性阅读量要求，看的是内容是否有信息增量、有没有带来真实反馈。"]),
        ("请问 C7 传播数据要截图吗，还是给后台链接？",
         ["后台截图 + 链接都给，截图能证明是真实发布而不是本地草稿。"]),
        ("C7 可以发在小红书上吗，还是只能公众号？",
         ["平台不限，公众号/小红书/知乎都行，同一篇内容多平台分发更好。"]),
    ],
    "C8": [
        ("C8 的 proposal 里 拿来主义 至少要写几个来源？",
         ["至少 3 个，并且每个都要写清楚 adopted / removed / improved，只列链接不算。"]),
        ("请问 C8 的 demo 可以是本地跑的原型吗，必须部署吗？",
         ["本地能跑通的原型可以，但要有一段能复现的验证记录，最好有录屏。"]),
        ("C8 的 AAR 是每周都要交吗？",
         ["每周一份，核心是 ΔR（预期 vs 实际），不是流水账。"]),
        ("C8 说要真实客户，我们现在没有客户怎么办？",
         ["先用真实约束替代真实客户：真实数据、真实 deadline、真实验收人，三者至少占两个。"]),
        ("C8 的早期验证物可以是一份技术方案文档吗？",
         ["可以，但只有文档说服力有限，能跑的代码/可点的原型权重更高。"]),
    ],
}

# Generic fallbacks for messages that are not part of the question bank.
ANSWER_TEMPLATES = [
    "老师上次课说过，{topic} 按 CHALLENGE.md 里的验收标准来就行，别自己加戏。",
    "建议先看一遍 {topic} 的评分细则，里面写了权重，比猜靠谱。",
    "这个我踩过坑：{pitfall}。改完就过了。",
    "我理解是 {rule}，如果不确定可以 @助教-小林 确认一下。",
    "我当时先做了一遍最小版，跑通再补细节，效率高很多。",
]

PITFALLS = [
    "文件命名不对会被判为没交，一定要按 姓名_C编号_类型 的格式",
    "README 里没有运行说明，验证人复现不了就直接打回",
    "AI 日志只贴了一句 prompt，会被认为没有真实协作过程",
    "仓库是 private 的时候记得给老师加 collaborator",
    "提交前先本地跑一遍，别等验证的时候才发现报错",
]

RULES = [
    "每个 challenge 至少交产出 + AI 日志 + 拿来说明三件",
    "C8 需要 proposal + demo + AI日志 + 拿来说明 + AAR",
    "字数不设下限，但内容要能被别人复现",
]

RESOURCES = [
    ("GitHub 官方 Git 手册（中文版）", "https://git-scm.com/book/zh/v2"),
    ("SKILL.md 写法参考：Agent Skills 文档", "https://docs.claude.com/en/docs/agents-and-tools/agent-skills"),
    ("chatlog：微信聊天记录导出工具", "https://github.com/sjzar/chatlog"),
    ("wechat-cli：CLI-first 微信消息导出", "https://github.com/freestylefly/wechat-cli"),
    ("KSTAR 认知循环讲义（课程内部分享）", "https://example.edu/kstar-lecture"),
    ("SQLite FTS5 全文检索文档", "https://sqlite.org/fts5.html"),
    ("写论文时好用的文献管理：Zotero 入门", "https://www.zotero.org/"),
    ("C6 部署踩坑合集（同学整理）", "https://example.edu/c6-deploy-notes"),
]

DISCUSSIONS = [
    "我觉得 C5 最难的不是写代码，是让别人能看懂你的仓库结构。",
    "同意，README 写清楚比代码写得多更重要，尤其是复现步骤。",
    "昨天试了下把分类器换成 LLM，准确率上去了但延迟太高，还在权衡。",
    "我们的方案是先做规则再做 LLM 兜底，成本可控一些。",
    "有个问题一直没想明白：到底要不要给每个学生建独立画像，会不会过度设计。",
    "先把最小闭环跑起来，画像可以后面再加，不然永远在建模。",
    "群里消息太多了，老师根本翻不过来，这才是真需求。",
    "所以自动归档提交记录这件事，价值比我们想的大。",
    "我打算这周先把提交检测做出来，哪怕准确率只有 70%。",
    "70% 也比人工翻群强，先跑起来再迭代。",
    "大家有没有觉得微信文件三天就过期这个问题很坑。",
    "过期前自动归档掉，这个我可以做成一个 skill。",
    "我在想 AAR 的 ΔR 到底怎么量化，纯文字描述太虚了。",
    "我觉得可以定几个可数的指标，比如计划交付物数量 vs 实际数量。",
    "这周大家都在赶 C6，感觉群里安静了不少。",
    "越到后面越难，光靠热情撑不住了。",
]

SOCIAL = [
    "早上好，今天有人去图书馆吗",
    "哈哈哈哈这个梗我笑死",
    "食堂今天的糖醋排骨不错",
    "有没有人一起去打球",
    "周末快乐！",
    "困了，先去睡，明天继续",
    "收到收到",
    "好耶",
    "这个表情包笑死我了",
    "刚下课，马上看群",
    "今晚谁在实验室，帮忙占个座",
    "咖啡续命中",
    "谢谢老师！",
    "大家晚安",
    "有人知道二教 302 的网怎么连吗",
    "今天好冷，记得加衣服",
    "外卖到了，先吃",
    "笑死，刚发现我把文件名写错了",
    "求个充电宝，在线等",
    "刚看到消息，现在爬楼",
    "下午的课换教室了吗",
    "什么时候放寒假啊",
    "我请客，谁来",
    "这周过得好快",
    "有人拼单奶茶吗",
    "刚跑完步，爽",
    "图书馆四楼没位置了",
    "救命，我的电脑又蓝屏了",
    "好困，但还要赶 C 的作业",
    "今天日推不错",
    "第一次用 Figma，还挺好玩",
    "楼下的猫又来蹭饭了",
    "哈哈哈哈学到了",
    "感谢！",
    "我先去开个会，回来再看",
    "有人打游戏吗",
    "明天几点集合",
    "这个星期天真不想动",
    "已经连续三天熬夜了",
]

ANNOUNCEMENTS = [
    ("【通知】本周 {cid}（{name}）截止时间 {due}，请按 姓名_C{num}_{types} 命名提交，不要发压缩包。", "@所有人"),
    ("提醒一下，{cid} 的提交窗口本周五 23:59 关闭，逾期系统不再接收。", ""),
    ("本周三晚 20:00 加油站，主题：{topic}，有卡点的同学提前在群里接龙。", "@所有人"),
    ("【重要】C7 收尾的同时，C8 的真实项目 proposal 下周开始收，格式见群文件《C8 提交规范》。", "@所有人"),
    ("周五的分享会改到周四下午 4 点，会议室不变。", ""),
]

CHALLENGE_NAMES = {c: c for c in []}


class Corpus:
    def __init__(self) -> None:
        self.cfg = Config(ROOT)
        self.rng = random.Random(SEED)
        self.students = {s["student_id"]: s for s in self.cfg.students}
        self.teacher = self.cfg.teachers[0]
        self.assistant = self.cfg.teachers[1]
        self.challenges = self.cfg.challenges["by_id"]
        self.messages: list[dict] = []
        self.counter = 0
        self.labels: dict[str, str] = {}

    # -- helpers ---------------------------------------------------------
    def ts(self, day: datetime, hour: int | None = None, minute: int | None = None) -> datetime:
        hour = hour if hour is not None else self.rng.choice(HOURS)
        minute = minute if minute is not None else self.rng.randint(0, 59)
        return day.replace(hour=hour, minute=minute, second=self.rng.randint(0, 59))

    def active(self, student_id: str, when: datetime) -> bool:
        if student_id in SILENT_SINCE_START:
            return False
        cutoff = SILENT_AFTER.get(student_id)
        return cutoff is None or when < cutoff

    def emit(
        self,
        when: datetime,
        student_id: str | None,
        msg_type: str,
        content: str,
        intent: str,
        challenge: str | None = None,
        media_ref: str | None = None,
        reply_to: str | None = None,
        sender_role: str = "student",
    ) -> str:
        if when > NOW:
            when = NOW - timedelta(minutes=self.rng.randint(1, 90))
        self.counter += 1
        msg_id = f"m{self.counter:05d}"
        if sender_role == "student" and student_id is None:
            sender_role = "system"
        if sender_role == "teacher":
            sender = {"wechat_id": self.teacher["wechat_id"], "nickname": self.teacher["nickname"]}
        elif sender_role == "assistant":
            sender = {"wechat_id": self.assistant["wechat_id"], "nickname": self.assistant["nickname"]}
        elif sender_role == "system":
            sender = {"wechat_id": "wx_system", "nickname": "系统"}
        else:
            stu = self.students[student_id]
            sender = {"wechat_id": stu["wechat_id"], "nickname": stu["nickname"]}
        self.messages.append(
            {
                "msg_id": msg_id,
                "timestamp": when.isoformat(timespec="seconds"),
                "group": self.cfg.group["group"]["name"],
                "sender": sender,
                "type": msg_type,
                "content": content,
                "media_ref": media_ref,
                "reply_to": reply_to,
            }
        )
        self.labels[msg_id] = intent
        return msg_id

    def pick_student(self, when: datetime, pool: list[str] | None = None) -> str:
        pool = pool or list(self.students.keys())
        active = [sid for sid in pool if self.active(sid, when)]
        return self.rng.choice(active or ["S01"])

    # -- scenarios -------------------------------------------------------
    def scenario_kickoff(self) -> None:
        day = START
        self.emit(self.ts(day, 8, 30), None, "system", "王老师 邀请 蒋南星 加入了群聊", "system")
        self.emit(
            self.ts(day, 9, 5), None, "text",
            "【群公告】Elite20 AI+X 2026 秋季班正式开课。本周开始按 C1→C8 依次推进，每周一个挑战，周三晚 8 点加油站，周日 23:59 截止。所有提交按 姓名_C编号_类型 命名，直接发群或发助教。",
            "announcement", sender_role="teacher",
        )
        for idx in range(4):
            self.emit(self.ts(day, 9, 10 + idx), self.pick_student(day), "text", self.rng.choice(SOCIAL), "social")
        self.emit(
            self.ts(day, 10, 2), None, "text",
            "群文件里放了《挑战总览》和《提交规范 v2》，先看完再提问，能省大家很多时间。",
            "announcement", sender_role="assistant",
        )

    def scenario_challenge(self, cid: str, week: datetime, partial: bool = False) -> None:
        """One challenge week: announce -> questions -> answers -> submissions -> resources."""
        ch = self.challenges[cid]
        num = cid[1:]
        due = datetime.fromisoformat(ch["due_date"]).replace(hour=23, minute=59, tzinfo=CST)
        types = "、".join(ch.get("required_kinds") or ["产出"])

        text, prefix = self.rng.choice(ANNOUNCEMENTS)
        body = text.format(
            cid=cid, name=ch["name_cn"], due=due.strftime("%m月%d日"),
            num=num, types=types, topic=ch["name_cn"],
        )
        self.emit(self.ts(week, 9, 10), None, "text", f"{prefix}{body}".strip(), "announcement", cid, sender_role="teacher")

        # --- questions across the week ---
        bank = list(QUESTION_BANK.get(cid, []))
        self.rng.shuffle(bank)
        limit = 2 if partial else 5
        asked: list[tuple[str, str, datetime, str]] = []
        for idx, (question, answers) in enumerate(bank[:limit]):
            when = self.ts(week + timedelta(days=idx % 5), self.rng.choice([10, 11, 14, 15, 20, 21]))
            asker = self.pick_student(when)
            qid = self.emit(when, asker, "text", question, "question", cid)
            asked.append((qid, asker, when, self.rng.choice(answers)))

        # --- answers: some threaded, some only by time proximity ---
        for qid, asker, q_when, body in asked:
            if self.rng.random() < 0.15:
                continue  # left unanswered on purpose -> alert signal
            when = q_when + timedelta(minutes=self.rng.randint(3, 90))
            if self.rng.random() < 0.45:
                self.emit(when, None, "text", body, "answer", cid, reply_to=qid, sender_role="teacher")
            else:
                responder = self.pick_student(when, [s for s in self.students if s != asker])
                self.emit(when, responder, "text", body, "answer", cid,
                          reply_to=qid if self.rng.random() < 0.7 else None)
            # occasionally a third voice chimes in on the same thread
            if self.rng.random() < 0.25:
                follow = when + timedelta(minutes=self.rng.randint(2, 20))
                responder = self.pick_student(follow, [s for s in self.students if s not in (asker,)])
                self.emit(follow, responder, "text",
                          self.rng.choice(ANSWER_TEMPLATES).format(
                              topic=ch["name_cn"], link=self.rng.choice(RESOURCES)[1],
                              pitfall=self.rng.choice(PITFALLS), rule=self.rng.choice(RULES)),
                          "answer", cid, reply_to=qid if self.rng.random() < 0.5 else None)

        # --- submissions inside the week, before the deadline ---
        submitters = [s for s in SUBMIT_PLAN.get(cid, []) if self.active(s, week)]
        for sid in submitters:
            when = due - timedelta(days=self.rng.randint(0, 5), hours=self.rng.randint(0, 9),
                                   minutes=self.rng.randint(0, 59))
            if when < week:
                when = week + timedelta(days=1, hours=self.rng.randint(9, 22))
            self._emit_submission(sid, cid, when, ch)

        # --- resources ---
        for _ in range(1 if partial else 2):
            when = self.ts(week + timedelta(days=self.rng.randint(0, 5)), self.rng.choice([11, 15, 16, 20, 22]))
            title, link = self.rng.choice(RESOURCES)
            self.emit(when, self.pick_student(when), "link", f"{title} {link}", "resource", cid, media_ref=link)

        # --- discussion thread ---
        base = self.ts(week + timedelta(days=self.rng.randint(1, 5)), self.rng.choice([20, 21, 22]))
        for idx in range(2 if partial else 4):
            when = base + timedelta(minutes=idx * self.rng.randint(2, 12))
            self.emit(when, self.pick_student(when), "text",
                      DISCUSSIONS[(self.counter + idx) % len(DISCUSSIONS)], "discussion", cid)

    def _emit_submission(self, sid: str, cid: str, when: datetime, ch: dict) -> None:
        stu = self.students[sid]
        nick = stu["nickname"]
        required = ch.get("required_kinds") or ["产出"]
        kinds = PARTIAL.get((sid, cid), required)
        for kind in kinds:
            ext = {"proposal": ".md", "demo": ".zip", "AAR": ".md"}.get(kind, ".md")
            filename = f"{nick}_{cid}_{kind}{ext}"
            t = when + timedelta(minutes=self.rng.randint(0, 25))
            self.emit(t, sid, "file", f"{cid} {kind}", "submission", cid,
                      media_ref=f"群文件/{nick}/{filename}")
        if self.rng.random() < 0.45:
            self.emit(
                when + timedelta(minutes=self.rng.randint(26, 40)), sid, "text",
                self.rng.choice([f"老师 {cid} 交了，麻烦查收", f"C{cid[1:]} 提交完毕，谢谢",
                                 f"{cid} 的产出和日志都在上面"]),
                "submission", cid,
            )
        if self.rng.random() < 0.3:
            self.emit(when + timedelta(minutes=self.rng.randint(45, 180)), None, "text",
                      self.rng.choice(["收到", "好的，看到了", "已记录，辛苦"]),
                      "answer", cid, sender_role="assistant")

    def scenario_upcoming(self) -> None:
        """C8 is announced but not started: proposal questions only."""
        week = START + timedelta(days=49)  # week 8
        self.emit(self.ts(week, 9, 20), None, "text",
                  "【预告】下周开始进入 C8 真实项目落地。C8 不是作业，是要交付给真实用户的东西，proposal 里必须写清楚拿来主义分析和早期验证物。",
                  "announcement", "C8", sender_role="teacher")
        for idx, (question, answers) in enumerate(QUESTION_BANK["C8"][:3]):
            when = week + timedelta(days=idx, hours=self.rng.randint(9, 21))
            asker = self.pick_student(when)
            qid = self.emit(when, asker, "text", question, "question", "C8")
            if idx != 2:
                self.emit(when + timedelta(minutes=self.rng.randint(5, 40)),
                          None, "text", self.rng.choice(answers),
                          "answer", "C8", reply_to=qid, sender_role="teacher")

    def scenario_daily_noise(self) -> None:
        day = START
        while day <= NOW:
            if day.weekday() < 6:
                for _ in range(self.rng.randint(4, 7)):
                    when = self.ts(day)
                    self.emit(when, self.pick_student(when), "text", self.rng.choice(SOCIAL), "social")
            if day.weekday() in (2, 4) and self.rng.random() < 0.5:
                when = self.ts(day, self.rng.choice([21, 22]))
                cid = f"C{self.rng.randint(1, 6)}"
                self.emit(when, self.pick_student(when), "text",
                          f"我把 {cid} 发到助教邮箱了", "submission", cid)
            day += timedelta(days=1)

    def scenario_media(self) -> None:
        day = START + timedelta(days=2)
        while day <= NOW:
            if self.rng.random() < 0.5:
                when = self.ts(day, self.rng.choice([12, 13, 19, 21, 23]))
                kind = self.rng.choice(["image", "image", "voice", "system"])
                sid = self.pick_student(when)
                if kind == "image":
                    self.emit(when, sid, "image", "[图片]", "social",
                              media_ref=f"群图片/{sid}_{day.strftime('%m%d')}.jpg")
                elif kind == "voice":
                    self.emit(when, sid, "voice", "[语音]", "social",
                              media_ref=f"群语音/{sid}_{day.strftime('%m%d')}.silk")
                else:
                    self.emit(when, None, "system",
                              self.rng.choice(["你撤回了一条消息", "群公告已更新", "助教-小林 开启了全员禁言"]), "system")
            day += timedelta(days=3)

    # -- build -----------------------------------------------------------
    def build(self) -> dict:
        self.scenario_kickoff()
        week = START
        for cid in COMPLETED:
            self.scenario_challenge(cid, week)
            week += timedelta(days=7)
        self.scenario_challenge(IN_FLIGHT, week, partial=True)
        self.scenario_upcoming()
        self.scenario_daily_noise()
        self.scenario_media()

        self.messages = [m for m in self.messages if datetime.fromisoformat(m["timestamp"]) <= NOW]
        self.messages.sort(key=lambda m: m["timestamp"])

        remap: dict[str, str] = {}
        for idx, msg in enumerate(self.messages, 1):
            remap[msg["msg_id"]] = f"m{idx:05d}"
        for msg in self.messages:
            msg["msg_id"] = remap[msg["msg_id"]]
            if msg.get("reply_to"):
                msg["reply_to"] = remap.get(msg["reply_to"], msg["reply_to"])
        labels = {remap[k]: v for k, v in self.labels.items() if k in remap}

        out_dir = ROOT / "data"
        write_jsonl(out_dir / "messages.jsonl", self.messages)
        write_jsonl(out_dir / "labels.jsonl",
                    [{"msg_id": m["msg_id"], "intent": labels.get(m["msg_id"], "social")} for m in self.messages])
        # a small human-labelled sample kept separate, for the "did the generator-like
        # distribution flatter the classifier" question (see docs/VERIFICATION.md)
        return self.summary(labels)

    def summary(self, labels: dict) -> dict:
        counts: dict[str, int] = {}
        for value in labels.values():
            counts[value] = counts.get(value, 0) + 1
        senders = {msg["sender"]["nickname"] for msg in self.messages}
        return {
            "messages": len(self.messages),
            "intents": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "senders": len(senders),
            "first": self.messages[0]["timestamp"],
            "last": self.messages[-1]["timestamp"],
            "types": _count(msg["type"] for msg in self.messages),
        }


def _count(values) -> dict:
    out: dict[str, int] = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


def main() -> None:
    corpus = Corpus()
    summary = corpus.build()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"wrote {summary['messages']} messages -> data/messages.jsonl")


if __name__ == "__main__":
    main()
