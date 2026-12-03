"""自动提取: 从对话中提取结构化记忆"""
import re
from .db import ALLOWED_CLASSIFICATIONS
from .core import remember

# ── 自动提取 ─────────────────────────────────────────────────────────

# 主语检测：从文本中推断记忆关于谁
SUBJECT_PATTERNS = [
    (r'(?:我)?(?:女儿|闺女|女儿)', 'daughter'),
    (r'(?:我)?(?:儿子)', 'son'),
    (r'(?:我)?(?:老婆|妻子|媳妇|爱人)', 'wife'),
    (r'(?:我)?(?:老公|丈夫)', 'husband'),
    (r'(?:我)?(?:的)?(?:孩子|小孩|娃)', 'child'),
    (r'(?:我)?(?:的)?(?:妈妈|母亲|爸爸|父亲|爹|娘)', 'parent'),
]


def detect_subject(text):
    """从对话文本中检测记忆主体是谁。自底向上匹配，优先匹配最具体的。"""
    # 检查每行开头的[用户]消息
    for pattern, subject in SUBJECT_PATTERNS:
        if re.search(pattern, text):
            return subject
    return 'self'


def extract(text, source='agent', auto_store=False, min_importance=3):
    """
    自动从对话文本中提取潜在的记忆条目。
    
    使用关键词模式匹配识别：
      - 用户偏好/习惯       → user
      - 决策/变更           → decision
      - 规则/约束           → rule
      - 知识/技能           → knowledge
      - 健康/体质           → health
      - 项目配置/架构       → project
      - 工作流/习惯         → workflow
      - 错误/修复           → error
    
    返回提取结果列表。auto_store=True 时自动写入数据库。
    """
    lines = text.split('\n')
    findings = []

    # ── 模式定义 ──
    patterns = {
        'preference': {
            'category': 'user',
            'importance': 4,
            'tags': 'preference',
            'patterns': [
            (r'(?:我)(?:喜欢|偏爱|习惯|常用|平时|更爱|就爱)(.{2,60})', '偏好'),
            (r'(?:我)?(?:(?:就|一直)?用|使用|都用)(.{2,60})(?:来做|处理|管理|跑)', '工具偏好'),
            (r'(?:最|比较|特别)(?:喜欢|偏爱|看重|关注)(.{2,60})', '偏好'),
            (r'(?:不|别|不要|不用)(?:喜欢|爱|用|看|碰)(.{2,60})', '偏好(否定)'),
            (r'(?:我)?(?:只用|就用|都用|统一用)(.{2,60})', '工具选择'),
            ]
        },
        'decision': {
            'category': 'decision',
            'importance': 5,
            'tags': 'decision',
            'patterns': [
            (r'(?:决定|就定|就这么办|就这个)(.{2,60})', '决策'),
            (r'(?:以后|之后)(?:就|都|全部|一律)(.{2,60})', '远期决策'),
            (r'(?:换成|改用|换到|迁移到|搬到|转到)(.{2,60})', '迁移决策'),
            (r'(?:放弃|不用|停止|停用|弃用)(.{2,60})', '放弃决策'),
            (r'(?:最终|综合|综合考虑)(.{2,60})', '综合决策'),
            ]
        },
        'rule': {
            'category': 'rule',
            'importance': 4,
            'tags': 'rule',
            'patterns': [
            (r'(?:必须|一定要|务必|切记|千万)(?:要|记得)?(.{2,60})', '约束'),
            (r'(?:不能|不可以|不得|禁止|严禁|不允许)(.{2,60})', '禁止'),
            (r'(?:记住|注意|提醒|小心中|留意)(.{2,60})', '提醒'),
            (r'(?:先|一定|记得)(?:要|得)?(.{2,40})(?:再|才)(.{2,40})', '流程规则'),
            ]
        },
        'knowledge': {
            'category': 'knowledge',
            'importance': 3,
            'tags': 'knowledge',
            'patterns': [
            (r'(?:原来|原来如此|知道了|明白了|搞懂了|理解了)(.{2,60})', '学习收获'),
            (r'(?:是指|即|意思是|本质上|其实就是)(.{2,60})', '定义'),
            (r'(?:意味着|对应的是|等价于)(.{2,60})', '对应关系'),
            (r'(?:相当于|可以理解为|可以看成)(.{2,60})', '类比理解'),
            ]
        },
        'health': {
            'category': 'health',
            'importance': 4,
            'tags': 'health',
            'patterns': [
                (r'(?:肝|脾|肾|肺|心|胃)(?:火|虚|湿热|寒|瘀|郁|气滞|血瘀)(.{0,30})', '体质/证型'),
                (r'(?:逍遥|归脾|六味|附子|桂枝|麻黄|小柴胡|半夏|黄连|黄芩|党参|黄芪|当归)(?:丸|汤|颗粒|片|口服液)', '方剂'),
                (r'(?:太冲|足三里|合谷|三阴交|涌泉|百会|风池|大椎|关元|气海|神阙)(?:穴)?', '穴位'),
                (r'(?:有点|感觉|觉得|最近|这几天)(.{2,20})(?:痛|痒|酸|麻|胀|不舒服|不对劲)', '症状'),
                (r'(?:熬夜|失眠|多梦|睡不好|睡不够)(.{0,30})', '睡眠问题'),
                (r'(?:舌|脉|苔|面色|唇色)(.{2,30})', '舌脉/望诊'),
            ]
        },
        'project': {
            'category': 'project',
            'importance': 4,
            'tags': 'project',
            'patterns': [
            (r'(?:跑在|部署在|搭建在|挂在|装在)(.{2,60})', '部署信息'),
            (r'(?:端口|地址|URL|路径|目录)(?:\s*[:：=]\s*)(.{2,60})', '配置项'),
            (r'(?:修复|解决|搞定)(?:了)?(.{2,80})', '修复记录'),
            (r'(?:原因是|根源是|根本原因)(.{2,80})', '根因分析'),
            (r'(?:方案|方法|做法|思路|策略)[:：](.{2,80})', '方案记录'),
            ]
        },
        'workflow': {
            'category': 'workflow',
            'importance': 3,
            'tags': 'workflow',
            'patterns': [
            (r'(?:每次|每次都要|一贯|惯例|按惯例)(.{2,60})', '工作流'),
            (r'(?:先|第一步|首先|步骤|流程|顺序)[:：](.{2,80})', '流程描述'),
            (r'(?:每周|每天|每月|定期|定时|固定)(.{2,60})', '定期任务'),
            ]
        },
        'error': {
            'category': 'error',
            'importance': 4,
            'tags': 'fix',
            'patterns': [
            (r'(?:报错|错误|异常|失败|卡住|崩溃|挂了|连不上)(.{2,80})', '错误记录'),
            (r'(?:解决|搞定|修复)(?:方法|方案|方式|思路)[:：]?(.{2,80})', '解决方案'),
            (r'(?:坑|坑点|注意|踩坑)(.{2,60})', '踩坑记录'),
            ]
        },
    }

    # ── 低优先级: 通用陈述/日常信息 (importance 1-2) ──
    # 这些模式捕获大量日常对话中的潜在有用信息，
    # 配合低 min_importance 存入后被遗忘系统自动筛选
    patterns['factoid'] = {
        'category': 'knowledge',
        'importance': 2,
        'tags': 'factoid',
        'patterns': [
            (r'(?:最近|这几天|昨天|今天|上周)(.{2,80})', '近期事件'),
            (r'(?:正在|在|现在)(?:做|弄|搞|跑|测|试|配置|搭建)(.{2,80})', '当前活动'),
            (r'(?:想|打算|准备|计划|考虑)(?:试试|试试看|试一下|做一下)(.{2,80})', '未来计划'),
            (r'(?:发现|注意到|观察到)(.{2,80})', '发现'),
            (r'(?:之前|上次|以前)(?:试过|用过|做过|跑过|测过)(.{2,80})', '历史经验'),
        ]
    }
    patterns['trivia'] = {
        'category': 'knowledge',
        'importance': 1,
        'tags': 'trivia',
        'patterns': [
            (r'(?:可以|能用|支持|兼容)(.{2,60})', '能力陈述'),
            (r'(?:目前|当前|现在)(?:是|有|在)(.{2,60})', '现状描述'),
            (r'(?:好像|似乎|可能|大概|也许)(.{2,60})', '不确定陈述'),
        ]
    }

    # ── 逐行匹配 ──
    subject = detect_subject(text)
    for line in lines:
        line = line.strip()
        if not line or len(line) < 6:
            continue

        # 跳过来自我自己(agent)的无关输出行
        skip_patterns = [
            r'^✅', r'^📌', r'^📭', r'^📋', r'^🗑️', r'^🗂️', r'^⬇️',
            r'^\[\#\d+\]', r'^```', r'^# ', r'^\- ', r'^\* ', r'^\d+\.',
            r'^\|', r'^root@', r'^\[.*\]', r'^用法:', r'^动作:',
            r'^  ', r'^ℹ️', r'^❌', r'^📝', r'^🧠', r'^\s*$',
        ]
        if any(re.match(sp, line) for sp in skip_patterns):
            continue

        for key, config in patterns.items():
            for pat, subtype in config['patterns']:
                m = re.search(pat, line)
                if m:
                    content = m.group(0).strip()
                    context = m.group(1).strip() if m.lastindex and m.group(1) else ''
                    # 去重：检查是否已提取过类似内容
                    if any(content in f.get('content','') or f.get('content','') in content for f in findings):
                        continue
                    findings.append({
                        'category': config['category'],
                        'importance': config['importance'],
                        'tags': config['tags'] + f',{subtype}',
                        'topic': subtype,
                        'content': content,
                        'context': context,
                        'source': source,
                        'subject': subject,
                    })

    # ── 输出结果 ──
    if not findings:
        print("📭 未从文本中提取到可记忆的内容")
        return

    # 去重：合并同话题+同内容的
    seen = set()
    unique = []
    for f in findings:
        key = (f['category'], f['topic'], f['content'][:50])
        if key not in seen:
            seen.add(key)
            unique.append(f)
    findings = unique

    print(f"🔍 自动提取到 {len(findings)} 条潜在记忆:\n")
    
    stored = 0
    for i, f in enumerate(findings, 1):
        exp = f" (⏰{f['importance']*7}d)" if f['importance'] <= 3 else " (永久)"
        print(f"  {i}. [{f['category']}] {f['topic']} ★{f['importance']}{exp}")
        print(f"     {f['content'][:120]}")
        
        if auto_store and f['importance'] >= min_importance:
            remember(
                f['category'],
                f['topic'],
                f['content'],
                tags=f['tags'],
                importance=f['importance'],
                source=f['source'],
                subject=f.get('subject', 'self'),
                expires=f"{f['importance']*7}d" if f['importance'] <= 3 else ''
            )
            stored += 1

    if auto_store:
        print(f"\n💾 已自动记忆 {stored} 条")
    else:
        print(f"\n💡 用 --auto-store 自动记忆\n"
              f"   或逐条用: python3 long_memory.py extract \"...\" --source {source} --store-idx 1,3")


