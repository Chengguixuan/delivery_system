import sqlite3
import os
import hashlib
import math
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), 'campus.db')

# ========== 常量定义 ==========
MIN_CREDIT_PUBLISH = 80
MIN_CREDIT_ACCEPT = 90
MAX_PENDING_TASKS = 5
PENALTY_RATE = 0.2  # 20%违约金
URGENT_PRICE_INCREASE = 1.2  # 紧急订单加价20%
MAX_CREDIT_SCORE = 120
OVERTIME_MINUTES = 10  # 超时10分钟判定
AUTO_CONFIRM_HOURS = 24  # 24小时自动确认
TASK_STATUS = {
    'PENDING': 'pending',              # 待接单
    'ACCEPTED': 'accepted',            # 已接单
    'IN_PROGRESS': 'in_progress',      # 进行中
    'PENDING_CONFIRMATION': 'pending_confirmation',  # 待确认
    'COMPLETED': 'completed',          # 已完成
    'CANCELLED_BY_PUBLISHER': 'cancelled_by_publisher',  # 发布者取消
    'CANCELLED_BY_ACCEPTOR': 'cancelled_by_acceptor',    # 跑腿员取消
    'COMPLAINT': 'complaint',          # 投诉中
    'COMPLAINT_SUPPORTED': 'complaint_supported',  # 投诉成立
    'COMPLAINT_REJECTED': 'complaint_rejected',    # 投诉驳回
}

# ========== 公共工具函数 ==========
def get_db_connection():
    """获取数据库连接"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn

def hash_password(password):
    """密码哈希"""
    return hashlib.sha256(password.encode()).hexdigest()

def execute_query(query, params=()):
    """执行查询并返回结果"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return cursor.fetchall()
    finally:
        conn.close()

def execute_update(query, params=()):
    """执行更新操作"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        conn.commit()
        return cursor.rowcount
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()

def execute_scalar(query, params=()):
    """执行查询并返回单个值"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        result = cursor.fetchone()
        return result[0] if result else None
    finally:
        conn.close()

# ========== 验证函数 ==========
def validate_username(username):
    """验证用户名"""
    if len(username) < 3 or len(username) > 20:
        return False, "用户名长度需在3-20个字符之间"
    return True, "用户名有效"

def validate_password(password):
    """验证密码"""
    if len(password) < 6:
        return False, "密码至少需要6位"
    
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_letter and has_digit):
        return False, "密码必须包含字母和数字"
    
    return True, "密码有效"

def check_credit_score(user_id, min_score):
    """检查用户信用分"""
    score = execute_scalar("SELECT credit_score FROM users WHERE id = ?", (user_id,))
    if score is None:
        return False, "用户不存在"
    if score < min_score:
        return False, f"信用分不足{min_score}分"
    return True, "信用分达标"

# ========== 用户相关操作 ==========
def create_user(username, password):
    """创建新用户"""
    valid, msg = validate_username(username)
    if not valid:
        return False, msg
    
    valid, msg = validate_password(password)
    if not valid:
        return False, msg
    
    password_hash = hash_password(password)
    
    try:
        execute_update("INSERT INTO users (username, password_hash) VALUES (?, ?)", 
                      (username, password_hash))
        return True, "注册成功"
    except sqlite3.IntegrityError:
        return False, "用户名已存在"
    except Exception as e:
        return False, f"注册失败: {str(e)}"

def verify_user(username, password):
    """验证用户登录"""
    try:
        users = execute_query("SELECT * FROM users WHERE username = ?", (username,))
        
        if not users:
            return False, "用户名或密码错误", None
        
        user = dict(users[0])
        if user['password_hash'] != hash_password(password):
            return False, "用户名或密码错误", None
        
        if user['role'] == 'banned':
            return False, "账号已被封禁，请联系管理员", None
        
        # 检查并恢复信用分
        check_and_recover_credit_score(user['id'])
        
        # 获取更新后的用户数据
        updated_user = get_user_by_id(user['id'])
        if not updated_user:
            return False, "用户数据获取失败", None
        
        user_data = {
            'id': updated_user['id'],
            'username': updated_user['username'],
            'role': updated_user['role'],
            'credit_score': updated_user['credit_score'],
            'balance': updated_user['balance']
        }
        return True, "登录成功", user_data
        
    except Exception as e:
        return False, f"登录失败: {str(e)}", None

def get_user_by_id(user_id):
    """根据ID获取用户信息"""
    users = execute_query('''
        SELECT id, username, role, balance, credit_score, created_at, last_login_date,
               (SELECT COUNT(*) FROM tasks WHERE publisher_id = users.id) as published_tasks,
               (SELECT COUNT(*) FROM tasks WHERE acceptor_id = users.id) as accepted_tasks
        FROM users WHERE id = ?
    ''', (user_id,))
    
    if users:
        return dict(users[0])
    return None

def count_user_pending_tasks(user_id):
    """统计用户的待接单任务数"""
    return execute_scalar("""
        SELECT COUNT(*) FROM tasks 
        WHERE publisher_id = ? AND status = 'pending'
    """, (user_id,)) or 0

def get_all_users(limit=100, offset=0):
    """获取所有用户列表"""
    users = execute_query('''
        SELECT id, username, role, balance, credit_score, created_at, last_login_date,
               (SELECT COUNT(*) FROM tasks WHERE publisher_id = users.id) as published_tasks,
               (SELECT COUNT(*) FROM tasks WHERE acceptor_id = users.id) as accepted_tasks
        FROM users ORDER BY id DESC LIMIT ? OFFSET ?
    ''', (limit, offset))
    
    return [dict(user) for user in users]

def update_user_balance(user_id, amount, admin_id, reason=""):
    """管理员调整用户余额"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute('BEGIN')
        
        cursor.execute('UPDATE users SET balance = balance + ? WHERE id = ?', (amount, user_id))
        cursor.execute('''
            INSERT INTO transactions (user_id, amount, type, description, admin_id)
            VALUES (?, ?, 'admin_adjustment', ?, ?)
        ''', (user_id, amount, reason, admin_id))
        
        conn.commit()
        return True
    except Exception as e:
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()

def get_user_transactions(user_id):
    """获取用户交易记录"""
    transactions = execute_query('''
        SELECT t.*, u.username as admin_name
        FROM transactions t
        LEFT JOIN users u ON t.admin_id = u.id
        WHERE t.user_id = ?
        ORDER BY t.created_at DESC LIMIT 50
    ''', (user_id,))
    
    return [dict(trans) for trans in transactions]

# ========== 信用分管理 ==========
def update_credit_score_safe(user_id, change, reason=""):
    """安全更新信用分"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        cursor.execute("SELECT credit_score FROM users WHERE id = ?", (user_id,))
        user = cursor.fetchone()
        if not user:
            conn.rollback()
            return False, "用户不存在"
        
        current_score = user['credit_score']
        new_score = max(0, min(MAX_CREDIT_SCORE, current_score + change))
        
        cursor.execute("UPDATE users SET credit_score = ? WHERE id = ?", (new_score, user_id))
        
        # 记录信用分变动
        cursor.execute('''
            INSERT INTO credit_history (user_id, change_amount, new_score, reason)
            VALUES (?, ?, ?, ?)
        ''', (user_id, change, new_score, reason))
        
        conn.commit()
        return True, f"信用分更新: {current_score} → {new_score}"
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"信用分更新失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def check_and_recover_credit_score(user_id):
    """检查并恢复信用分（每天+1，上限120）"""
    today = datetime.now().strftime('%Y-%m-%d')
    
    # 使用单条SQL语句完成检查和更新
    rowcount = execute_update("""
        UPDATE users 
        SET credit_score = MIN(120, credit_score + 1),
            last_login_date = ?
        WHERE id = ? AND (last_login_date IS NULL OR last_login_date != ?)
    """, (today, user_id, today))
    
    return rowcount > 0

# ========== 任务查询和筛选 ==========
def get_available_tasks_sorted(exclude_user_id=None, min_price=None, 
                               max_price=None, deadline=None, sort_by=None):
    """获取已排序和筛选的任务
    
    Args:
        exclude_user_id: 排除的用户ID
        min_price: 最低报酬
        max_price: 最高报酬  
        deadline: 截止日期（YYYY-MM-DD格式）
        sort_by: 排序方式 ('urgent_deadline', 'urgent_price', 'deadline', 'price_high', 'price_low')
    """
    query = """
        SELECT t.*, u.username as publisher_name 
        FROM tasks t 
        JOIN users u ON t.publisher_id = u.id 
        WHERE t.status = 'pending'
    """
    params = []
    
    if exclude_user_id:
        query += " AND t.publisher_id != ?"
        params.append(exclude_user_id)
    
    # 添加筛选条件
    if min_price is not None:
        query += " AND t.price >= ?"
        params.append(min_price)
    
    if max_price is not None:
        query += " AND t.price <= ?"
        params.append(max_price)
    
    if deadline:
        # 按日期筛选：只比较日期部分，不比较时间
        query += " AND DATE(t.deadline) <= ?"
        params.append(deadline)
    
    # 根据排序参数设置排序规则
    if sort_by == 'urgent_deadline':
        # 紧急优先 + 截止时间最近 + 报酬最高
        query += " ORDER BY t.is_urgent DESC, t.deadline ASC, t.price DESC"
    elif sort_by == 'urgent_price':
        # 紧急优先 + 报酬最高 + 截止时间最近
        query += " ORDER BY t.is_urgent DESC, t.price DESC, t.deadline ASC"
    elif sort_by == 'deadline':
        # 仅按截止时间最近
        query += " ORDER BY t.deadline ASC, t.price DESC"
    elif sort_by == 'price_high':
        # 仅按报酬最高
        query += " ORDER BY t.price DESC, t.deadline ASC"
    elif sort_by == 'price_low':
        # 仅按报酬最低
        query += " ORDER BY t.price ASC, t.deadline ASC"
    else:
        # 默认排序：紧急任务优先 -> 截止时间近优先 -> 报酬高优先
        query += " ORDER BY t.is_urgent DESC, t.deadline ASC, t.price DESC"
    
    tasks = execute_query(query, params)
    return [dict(task) for task in tasks]

def get_all_tasks_paginated(limit=100, offset=0, status_filter=None):
    """获取所有任务（支持状态筛选）"""
    query = """
        SELECT t.*, u1.username as publisher_name, u2.username as acceptor_name
        FROM tasks t
        LEFT JOIN users u1 ON t.publisher_id = u1.id
        LEFT JOIN users u2 ON t.acceptor_id = u2.id
    """
    params = []
    
    if status_filter:
        query += " WHERE t.status = ?"
        params.append(status_filter)
    
    query += " ORDER BY t.created_at DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])
    
    tasks = execute_query(query, params)
    return [dict(task) for task in tasks]

def get_all_transactions(limit=100, offset=0):
    """获取所有交易记录"""
    transactions = execute_query('''
        SELECT t.*, u.username
        FROM transactions t
        LEFT JOIN users u ON t.user_id = u.id
        ORDER BY t.created_at DESC LIMIT ? OFFSET ?
    ''', (limit, offset))
    
    return [dict(trans) for trans in transactions]

# ========== 任务核心操作 ==========
def can_user_publish_task(user_id):
    """检查用户是否可以发布任务"""
    # 检查信用分
    user_data = get_user_by_id(user_id)
    if not user_data:
        return False, "用户不存在"
    
    if user_data['credit_score'] < 80:
        return False, "信用分不足80，无法发布新任务"
    
    # 检查待接单任务数量（只统计pending状态）
    pending_count = count_user_pending_tasks(user_id)
    if pending_count >= 5:
        return False, "待接单任务数已达上限（最多5个）"
    
    return True, "可以发布任务"

def create_task(title, description, price, location_from, location_to, 
                deadline, publisher_id, is_urgent=False, task_type="代买+代送"):
    """创建新任务（支持紧急订单）"""
    valid, msg = can_user_publish_task(publisher_id)
    if not valid:
        return False, msg
    
    # 计算最终价格
    final_price = price
    if is_urgent:
        final_price = price * URGENT_PRICE_INCREASE
        final_price = math.ceil(final_price)  # 加价20%并向上取整
    
    try:
        # 修改INSERT语句，添加task_type字段
        execute_update("""
            INSERT INTO tasks (title, description, price, location_from, location_to, 
                              deadline, is_urgent, original_price, publisher_id, 
                              final_price, task_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (title, description, final_price, location_from, location_to, 
              deadline, 1 if is_urgent else 0, price, publisher_id, 
              final_price, task_type))
        
        msg = "任务发布成功"
        if is_urgent:
            msg += f"（紧急订单已自动加价20%，最终价格：¥{final_price:.2f}）"
        return True, msg
        
    except Exception as e:
        return False, f"任务发布失败: {str(e)}"

def get_available_tasks(exclude_user_id=None):
    """获取所有可接取的任务"""
    return get_available_tasks_sorted(exclude_user_id=exclude_user_id)

def get_task_by_id(task_id):
    """根据ID获取任务"""
    tasks = execute_query("""
        SELECT t.*, u1.username as publisher_name, u2.username as acceptor_name
        FROM tasks t 
        LEFT JOIN users u1 ON t.publisher_id = u1.id 
        LEFT JOIN users u2 ON t.acceptor_id = u2.id 
        WHERE t.id = ?
    """, (task_id,))
    
    if tasks:
        task = dict(tasks[0])
        # 添加紧急订单显示信息
        if task.get('is_urgent'):
            task['urgency_display'] = '🔥紧急订单'
            if task.get('original_price'):
                task['price_info'] = f"原价¥{task['original_price']:.2f} → 加价后¥{task['price']:.2f}"
        else:
            task['urgency_display'] = '普通订单'
        return task
    return None

def accept_task(task_id, acceptor_id):
    """接受任务 - 增强并发控制"""
    valid, msg = check_credit_score(acceptor_id, MIN_CREDIT_ACCEPT)
    if not valid:
        return False, msg
    
    task = get_task_by_id(task_id)
    if not task or task['status'] != 'pending':
        return False, "任务已被接取或不存在"
    
    # 检查余额是否足够支付违约金
    penalty = math.ceil(task['price'] * PENALTY_RATE)  # 向上取整到元
    balance = execute_scalar("SELECT balance FROM users WHERE id = ?", (acceptor_id,))
    if balance < penalty:
        return False, f"余额不足，需要至少{penalty:.2f}元作为保证金"
    
    # 检查是否是自己发布的任务
    if task['publisher_id'] == acceptor_id:
        return False, "不能接取自己发布的任务"
    
    # 使用更严格的并发控制
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        # 使用 SELECT ... FOR UPDATE 锁定任务行（SQLite使用 NOWAIT 避免阻塞）
        cursor.execute("""
            SELECT status, publisher_id, price 
            FROM tasks 
            WHERE id = ? AND status = 'pending'
            LIMIT 1
        """, (task_id,))
        
        task_row = cursor.fetchone()
        if not task_row:
            conn.rollback()
            return False, "任务已被他人接取"
        
        # 再次检查是否是自己发布的任务
        if task_row['publisher_id'] == acceptor_id:
            conn.rollback()
            return False, "不能接取自己发布的任务"
        
        # 使用原子性更新操作
        cursor.execute("""
            UPDATE tasks 
            SET status = 'accepted', acceptor_id = ?, accepted_at = CURRENT_TIMESTAMP 
            WHERE id = ? AND status = 'pending'
        """, (acceptor_id, task_id))
        
        # 检查是否成功更新
        if cursor.rowcount == 0:
            conn.rollback()
            return False, "任务已被他人接取"
        
        conn.commit()
        return True, "任务接取成功"
        
    except sqlite3.IntegrityError:
        if conn:
            conn.rollback()
        return False, "任务已被他人接取"
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"接取失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def get_user_tasks_as_publisher(user_id, status_filter=None):
    """获取用户作为发布者的任务"""
    query = """
        SELECT t.*, u.username as acceptor_name 
        FROM tasks t 
        LEFT JOIN users u ON t.acceptor_id = u.id 
        WHERE t.publisher_id = ?
    """
    params = [user_id]
    
    if status_filter:
        query += " AND t.status = ?"
        params.append(status_filter)
    
    query += " ORDER BY t.created_at DESC"
    
    tasks = execute_query(query, params)
    return [dict(task) for task in tasks]

def get_user_tasks_as_acceptor(user_id, status_filter=None):
    """获取用户作为接取者的任务"""
    query = """
        SELECT t.*, u.username as publisher_name 
        FROM tasks t 
        JOIN users u ON t.publisher_id = u.id 
        WHERE t.acceptor_id = ?
    """
    params = [user_id]
    
    if status_filter:
        query += " AND t.status = ?"
        params.append(status_filter)
    
    query += " ORDER BY t.created_at DESC"
    
    tasks = execute_query(query, params)
    return [dict(task) for task in tasks]

def start_task(task_id, acceptor_id):
    """开始执行任务"""
    rowcount = execute_update("""
        UPDATE tasks 
        SET status = 'in_progress', started_at = CURRENT_TIMESTAMP 
        WHERE id = ? AND acceptor_id = ? AND status = 'accepted'
    """, (task_id, acceptor_id))
    
    return (True, "任务已开始") if rowcount > 0 else (False, "任务不存在或状态不正确")

def complete_task_with_penalty(task_id, acceptor_id, proof_text, proof_image, final_price, penalty):
    if not proof_text and not proof_image:
        return False, "请至少提供图片或文字描述中的一项"
    
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        cursor.execute("""
            SELECT status, deadline FROM tasks 
            WHERE id = ? AND acceptor_id = ? AND status = 'in_progress'
        """, (task_id, acceptor_id))
        task = cursor.fetchone()
        if not task:
            conn.rollback()
            return False, "任务不存在或状态不正确"
        
        # 更新任务状态
        cursor.execute("""
            UPDATE tasks 
            SET status = ?, 
                proof_text = ?, proof_image = ?,
                final_price = ?, completed_at = CURRENT_TIMESTAMP
            WHERE id = ?
        """, (TASK_STATUS['PENDING_CONFIRMATION'], proof_text, proof_image, final_price, task_id))
        
        # 如果有罚款，记录罚款
        if penalty > 0:
            cursor.execute("""
                INSERT INTO penalties (task_id, amount, reason) 
                VALUES (?, ?, '超时10分钟以上罚款')
            """, (task_id, penalty))
        
        conn.commit()
        return True, "完成凭证已提交，等待对方确认"
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"完成任务失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def confirm_task_completion(task_id, publisher_id):
    """确认完成任务（发布者确认）"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        cursor.execute("""
            SELECT status, publisher_id, acceptor_id, COALESCE(final_price, price) as amount 
            FROM tasks 
            WHERE id = ? AND status = 'pending_confirmation'
        """, (task_id,))
        task = cursor.fetchone()
        
        if not task or task['publisher_id'] != publisher_id:
            conn.rollback()
            return False, "任务不存在或无权确认"
        
        acceptor_id = task['acceptor_id']
        amount = task['amount']
        
        # 检查发布者余额
        cursor.execute("SELECT balance FROM users WHERE id = ?", (publisher_id,))
        publisher = cursor.fetchone()
        if not publisher or publisher['balance'] < amount:
            conn.rollback()
            return False, f"余额不足（需要：{amount:.2f}元）"
        
        # 更新任务状态
        cursor.execute("""
            UPDATE tasks 
            SET status = 'completed', confirmed_at = CURRENT_TIMESTAMP 
            WHERE id = ?
        """, (task_id,))
        
        # 资金转账
        cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, publisher_id))
        cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, acceptor_id))
        
        # 记录交易
        cursor.execute("""
            INSERT INTO transactions (user_id, amount, type, description, task_id)
            VALUES (?, ?, 'task_payment', '任务完成支付', ?)
        """, (acceptor_id, amount, task_id))
        
        cursor.execute("""
            INSERT INTO transactions (user_id, amount, type, description, task_id)
            VALUES (?, ?, 'task_payment', '任务支出', ?)
        """, (publisher_id, -amount, task_id))
        
        conn.commit()
        
        # 更新信用分
        update_credit_score_safe(publisher_id, 1, f"确认任务#{task_id}完成")
        update_credit_score_safe(acceptor_id, 2, f"任务#{task_id}完成确认")
        
        return True, "订单确认成功，资金已转账"
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"确认失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def auto_cancel_overtime_tasks():
    """自动取消超时未开始的订单"""
    conn = get_db_connection()
    cancelled_count = 0
    try:
        cursor = conn.cursor()
        
        # 找出所有状态为 'accepted' 但超过10分钟未开始的任务
        cursor.execute("""
            SELECT id, publisher_id, acceptor_id, price 
            FROM tasks 
            WHERE status = 'accepted' 
            AND accepted_at <= datetime('now', '-10 minutes')
        """)
        
        tasks_to_cancel = cursor.fetchall()
        
        for task in tasks_to_cancel:
            task_id = task['id']
            publisher_id = task['publisher_id']
            acceptor_id = task['acceptor_id']
            price = task['price']
            
            # 检查是否是自己发布的任务
            if publisher_id == acceptor_id:
                continue
            
            # 开始事务
            cursor.execute("BEGIN")
            
            try:
                # 1. 计算违约金
                penalty = math.ceil(price * PENALTY_RATE)
                
                # 2. 检查余额是否足够
                cursor.execute("SELECT balance FROM users WHERE id = ?", (acceptor_id,))
                acceptor = cursor.fetchone()
                if not acceptor or acceptor['balance'] < penalty:
                    cursor.execute("ROLLBACK")
                    print(f"自动取消失败：跑腿员 {acceptor_id} 余额不足，无法支付违约金")
                    continue
                
                # 3. 从余额中扣除违约金
                cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (penalty, acceptor_id))
                
                # 4. 记录违约金交易
                cursor.execute("""
                    INSERT INTO transactions (user_id, amount, type, description, task_id)
                    VALUES (?, ?, 'penalty', '超时未开始违约金', ?)
                """, (acceptor_id, -penalty, task_id))
                
                # 5. 扣跑腿员信用分（放弃任务）
                cursor.execute("""
                    UPDATE users 
                    SET credit_score = MAX(0, credit_score - 3)
                    WHERE id = ?
                """, (acceptor_id,))
                
                # 记录信用分变动
                cursor.execute('''
                    INSERT INTO credit_history (user_id, change_amount, new_score, reason)
                    VALUES (?, ?, (SELECT credit_score FROM users WHERE id = ?), 
                            '系统自动取消：超时10分钟未开始任务')
                ''', (acceptor_id, -3, acceptor_id))
                
                # 6. 任务重新上架（更新价格，加上违约金）
                increased_price = price + penalty
                cursor.execute("""
                    UPDATE tasks 
                    SET status = 'pending', 
                        acceptor_id = NULL, 
                        price = ?,
                        cancelled_at = CURRENT_TIMESTAMP,
                        cancelled_reason = '超时未开始'
                    WHERE id = ?
                """, (increased_price, task_id))
                
                cursor.execute("COMMIT")
                cancelled_count += 1
                print(f"自动取消成功：任务 {task_id}，违约金¥{penalty:.2f}，新价格¥{increased_price:.2f}")
                
            except Exception as e:
                cursor.execute("ROLLBACK")
                print(f"取消任务 {task_id} 失败: {e}")
                continue
        
    except Exception as e:
        print(f"自动取消任务过程出错: {e}")
    finally:
        if conn:
            conn.close()
    
    return cancelled_count

def auto_cancel_expired_pending_tasks():
    """自动取消已过截止时间的待接单任务"""
    conn = get_db_connection()
    cancelled_count = 0
    try:
        cursor = conn.cursor()
        
        # 找出所有状态为 'pending' 且已过截止时间的任务
        cursor.execute("""
            SELECT id, publisher_id, price 
            FROM tasks 
            WHERE status = 'pending' 
            AND deadline <= datetime('now')
        """)
        
        tasks_to_cancel = cursor.fetchall()
        
        for task in tasks_to_cancel:
            task_id = task['id']
            publisher_id = task['publisher_id']
            price = task['price']
            
            # 开始事务
            cursor.execute("BEGIN")
            
            try:
                # 1. 更新任务状态
                cursor.execute("""
                    UPDATE tasks 
                    SET status = 'cancelled', 
                        cancelled_at = CURRENT_TIMESTAMP,
                        cancelled_reason = '已过截止时间'
                    WHERE id = ?
                """, (task_id,))
                
                # 2. 退还赏金给发布者（如果有预付款的话）
                # 注意：根据需求文档，这里可能不需要退款，因为发布任务时可能已经扣款
                # 如果有预扣款，添加退款逻辑：
                # cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (price, publisher_id))
                # cursor.execute("""
                #     INSERT INTO transactions (user_id, amount, type, description, task_id)
                #     VALUES (?, ?, 'refund_expired', '任务过期自动取消退还', ?)
                # """, (publisher_id, price, task_id))
                
                cursor.execute("COMMIT")
                cancelled_count += 1
                
            except Exception as e:
                cursor.execute("ROLLBACK")
                print(f"取消过期任务 {task_id} 失败: {e}")
                continue
        
    except Exception as e:
        print(f"自动取消过期任务过程出错: {e}")
    finally:
        if conn:
            conn.close()
    
    return cancelled_count

def auto_confirm_pending_orders():
    """自动确认超过24小时未确认的订单"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        # 找出超过24小时未确认的订单
        cursor.execute("""
            SELECT id, publisher_id, acceptor_id, COALESCE(final_price, price) as amount
            FROM tasks 
            WHERE status = 'pending_confirmation' 
            AND completed_at <= datetime('now', '-24 hours')
        """)
        
        tasks_to_confirm = cursor.fetchall()
        confirmed_count = 0
        
        for task in tasks_to_confirm:
            task_id = task['id']
            publisher_id = task['publisher_id']
            acceptor_id = task['acceptor_id']
            amount = task['amount']
            
            try:
                # 检查发布者余额
                cursor.execute("SELECT balance FROM users WHERE id = ?", (publisher_id,))
                publisher = cursor.fetchone()
                if not publisher or publisher['balance'] < amount:
                    print(f"自动确认失败：发布者 {publisher_id} 余额不足（需要：{amount:.2f}，实际：{publisher['balance'] if publisher else 0:.2f}）")
                    continue
                
                # 更新任务状态（添加 auto_confirmed = 1）
                cursor.execute("""
                    UPDATE tasks 
                    SET status = 'completed', 
                        confirmed_at = CURRENT_TIMESTAMP,
                        auto_confirmed = 1
                    WHERE id = ?
                """, (task_id,))
                
                # 资金转账
                cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (amount, publisher_id))
                cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, acceptor_id))
                
                # 记录交易
                cursor.execute("""
                    INSERT INTO transactions (user_id, amount, type, description, task_id)
                    VALUES (?, ?, 'auto_payment', '系统自动确认支付', ?)
                """, (acceptor_id, amount, task_id))
                
                cursor.execute("""
                    INSERT INTO transactions (user_id, amount, type, description, task_id)
                    VALUES (?, ?, 'auto_payment', '系统自动确认支出', ?)
                """, (publisher_id, -amount, task_id))
                
                # 增加信用分（跑腿员+2，发布者+1）
                cursor.execute("""
                    UPDATE users 
                    SET credit_score = MIN(120, credit_score + 2)
                    WHERE id = ?
                """, (acceptor_id,))
                
                cursor.execute('''
                    INSERT INTO credit_history (user_id, change_amount, new_score, reason)
                    VALUES (?, ?, (SELECT credit_score FROM users WHERE id = ?), 
                            '任务自动结算完成')
                ''', (acceptor_id, 2, acceptor_id, task_id))
                
                cursor.execute("""
                    UPDATE users 
                    SET credit_score = MIN(120, credit_score + 1)
                    WHERE id = ?
                """, (publisher_id,))
                
                cursor.execute('''
                    INSERT INTO credit_history (user_id, change_amount, new_score, reason)
                    VALUES (?, ?, (SELECT credit_score FROM users WHERE id = ?), 
                            '任务自动结算完成')
                ''', (publisher_id, 1, publisher_id, task_id))
                
                confirmed_count += 1
                print(f"自动确认成功：任务 {task_id}")
                    
            except Exception as e:
                print(f"自动确认任务 {task_id} 时出错: {e}")
                continue
        
        conn.commit()
        
        if confirmed_count > 0:
            print(f"自动确认总结：成功确认 {confirmed_count} 个超时订单")
        
        return confirmed_count
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"自动确认订单错误: {e}")
        return 0
    finally:
        if conn:
            conn.close()

def file_complaint(task_id, publisher_id, complaint_text):
    """发起投诉"""
    if not complaint_text.strip():
        return False, "请输入投诉原因"
    
    rowcount = execute_update("""
        UPDATE tasks 
        SET status = 'complaint', complaint_text = ?
        WHERE id = ? AND publisher_id = ? AND status = 'pending_confirmation'
    """, (complaint_text, task_id, publisher_id))
    
    return (True, "投诉已提交，等待管理员处理") if rowcount > 0 else (False, "任务不存在或状态不正确")

def cancel_task_by_publisher(task_id, publisher_id):
    """发布者取消任务"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        cursor.execute("""
            SELECT status FROM tasks 
            WHERE id = ? AND publisher_id = ? AND status = 'accepted'
        """, (task_id, publisher_id))
        
        if not cursor.fetchone():
            conn.rollback()
            return False, "任务不存在或状态不正确"
        
        # 扣信用分
        update_credit_success, _ = update_credit_score_safe(publisher_id, -1, f"取消任务#{task_id}（发布者）")
        if not update_credit_success:
            conn.rollback()
            return False, "信用分更新失败"
        
        # 更新任务状态
        cursor.execute("""
            UPDATE tasks 
            SET status = 'cancelled_by_publisher', cancelled_at = CURRENT_TIMESTAMP 
            WHERE id = ?
        """, (task_id,))
        
        conn.commit()
        return True, "任务取消成功，信用分-1"
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"取消失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def cancel_task_by_acceptor(task_id, acceptor_id):
    """跑腿员取消/放弃任务 - 修复违约金逻辑"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        cursor.execute("""
            SELECT status, price FROM tasks 
            WHERE id = ? AND acceptor_id = ? AND status = 'accepted'
        """, (task_id, acceptor_id))
        task = cursor.fetchone()
        
        if not task:
            conn.rollback()
            return False, "任务不存在或状态不正确"
        
        # 1. 计算违约金（任务报酬×20%，向上取整）
        penalty = math.ceil(task['price'] * PENALTY_RATE)
        
        # 2. 检查余额是否足够
        cursor.execute("SELECT balance FROM users WHERE id = ?", (acceptor_id,))
        acceptor = cursor.fetchone()
        if not acceptor or acceptor['balance'] < penalty:
            conn.rollback()
            return False, f"余额不足，无法支付违约金{penalty:.2f}元"
        
        # 3. 从余额中扣除违约金
        cursor.execute("UPDATE users SET balance = balance - ? WHERE id = ?", (penalty, acceptor_id))
        
        # 4. 记录违约金交易
        cursor.execute("""
            INSERT INTO transactions (user_id, amount, type, description, task_id)
            VALUES (?, ?, 'penalty', '放弃任务违约金', ?)
        """, (acceptor_id, -penalty, task_id))
        
        # 5. 扣信用分
        update_credit_success, _ = update_credit_score_safe(acceptor_id, -3, f"放弃任务#{task_id}")
        if not update_credit_success:
            conn.rollback()
            return False, "信用分更新失败"
        
        # 6. 增加任务价格（违约金累加到任务报酬中）
        increased_price = task['price'] + penalty
        cursor.execute("""
            UPDATE tasks 
            SET status = 'pending', 
                acceptor_id = NULL, 
                price = ?,
                cancelled_at = CURRENT_TIMESTAMP,
                cancelled_reason = '跑腿员放弃'
            WHERE id = ?
        """, (increased_price, task_id))
        
        conn.commit()
        return True, f"任务放弃成功，信用分-3，扣除违约金¥{penalty:.2f}，任务已重新发布（价格¥{increased_price:.2f}）"
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"取消失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def revoke_task(task_id, publisher_id):
    """撤销已发布但未被接取的任务"""
    rowcount = execute_update("""
        UPDATE tasks 
        SET status = 'cancelled_by_publisher', cancelled_at = CURRENT_TIMESTAMP 
        WHERE id = ? AND publisher_id = ? AND status = 'pending'
    """, (task_id, publisher_id))
    
    return (True, "任务撤销成功") if rowcount > 0 else (False, "任务不存在或状态不正确")

# ========== 投诉处理相关 ==========
def get_all_complaints():
    """获取所有投诉（完整版）"""
    complaints = execute_query('''
        SELECT 
            t.id as task_id,
            t.title,
            t.description,
            t.price,
            t.final_price,
            t.location_from,
            t.location_to,
            t.deadline,
            t.is_urgent,
            t.proof_text,
            t.proof_image,
            t.complaint_text,
            t.complaint_image,
            t.completed_at,
            t.created_at as complaint_time,
            t.publisher_id,
            t.acceptor_id,
            u1.username as publisher_name,
            u2.username as acceptor_name
        FROM tasks t
        LEFT JOIN users u1 ON t.publisher_id = u1.id
        LEFT JOIN users u2 ON t.acceptor_id = u2.id
        WHERE t.status = 'complaint'
        ORDER BY t.created_at DESC
    ''')
    
    # 转换为字典列表，并格式化显示字段
    result = []
    for complaint in complaints:
        complaint_dict = dict(complaint)
        
        # 格式化显示字段
        complaint_dict['pickup_location'] = complaint_dict['location_from']
        complaint_dict['delivery_location'] = complaint_dict['location_to']
        complaint_dict['expected_time'] = complaint_dict['deadline']
        complaint_dict['completed_time'] = complaint_dict['completed_at']
        
        result.append(complaint_dict)
    
    return result

def refund_to_publisher(task_id, publisher_id, amount, admin_id, remark=""):
    """退款给发布者（投诉成立时）"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        # 检查任务状态
        cursor.execute("SELECT status, publisher_id FROM tasks WHERE id = ?", (task_id,))
        task = cursor.fetchone()
        
        if not task or task['publisher_id'] != publisher_id:
            conn.rollback()
            return False
        
        # 退款给发布者（amount是已经扣除罚款的金额）
        cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, publisher_id))
        
        # 记录交易
        cursor.execute("""
            INSERT INTO transactions (user_id, amount, type, description, admin_id, task_id)
            VALUES (?, ?, 'complaint_refund', ?, ?, ?)
        """, (publisher_id, amount, remark, admin_id, task_id))
        
        conn.commit()
        return True
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()

def pay_to_acceptor(task_id, acceptor_id, amount, admin_id, remark=""):
    """支付给跑腿员（投诉驳回时）"""
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("BEGIN")
        
        # 检查任务状态
        cursor.execute("SELECT status, acceptor_id FROM tasks WHERE id = ?", (task_id,))
        task = cursor.fetchone()
        
        if not task or task['acceptor_id'] != acceptor_id:
            conn.rollback()
            return False
        
        # 支付给跑腿员（amount是已经扣除罚款的金额）
        cursor.execute("UPDATE users SET balance = balance + ? WHERE id = ?", (amount, acceptor_id))
        
        # 记录交易
        cursor.execute("""
            INSERT INTO transactions (user_id, amount, type, description, admin_id, task_id)
            VALUES (?, ?, 'complaint_payment', ?, ?, ?)
        """, (acceptor_id, amount, remark, admin_id, task_id))
        
        conn.commit()
        return True
        
    except Exception as e:
        if conn:
            conn.rollback()
        return False
    finally:
        if conn:
            conn.close()

def update_task_status(task_id, new_status):
    """更新任务状态"""
    execute_update("UPDATE tasks SET status = ? WHERE id = ?", (new_status, task_id))
    return True

# ========== 数据库初始化 ==========
def init_db():
    """初始化数据库"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 创建用户表
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            balance REAL DEFAULT 0.0,
            credit_score INTEGER DEFAULT 100,
            role TEXT DEFAULT 'user',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login_date DATE DEFAULT NULL
        )
    """)
    
    # 创建任务表
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            price REAL NOT NULL,
            original_price REAL,  -- 原价（紧急订单加价前）
            final_price REAL,  -- 最终价格（扣除罚款后）
            location_from TEXT NOT NULL,
            location_to TEXT NOT NULL,
            deadline TEXT NOT NULL,
            is_urgent BOOLEAN DEFAULT 0,
            status TEXT DEFAULT 'pending',
            publisher_id INTEGER NOT NULL,
            acceptor_id INTEGER,
            proof_text TEXT,
            proof_image TEXT,
            complaint_text TEXT,
            complaint_image TEXT,
            auto_confirmed BOOLEAN DEFAULT 0,
            cancelled_reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            accepted_at TIMESTAMP,
            started_at TIMESTAMP,
            completed_at TIMESTAMP,
            confirmed_at TIMESTAMP,
            cancelled_at TIMESTAMP,
            FOREIGN KEY (publisher_id) REFERENCES users (id) ON DELETE CASCADE,
            FOREIGN KEY (acceptor_id) REFERENCES users (id) ON DELETE CASCADE
        )
    """)
    
    # 创建交易记录表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount DECIMAL(10, 2) NOT NULL,
            type VARCHAR(50) NOT NULL,
            description TEXT,
            admin_id INTEGER,
            task_id INTEGER,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (admin_id) REFERENCES users(id) ON DELETE CASCADE,
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
        )
    ''')
    
    # 创建罚金表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS penalties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            amount DECIMAL(10, 2) NOT NULL,
            reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
        )
    ''')
    
    # 创建信用历史表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS credit_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            change_amount INTEGER NOT NULL,
            new_score INTEGER NOT NULL,
            reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')
    
    # 创建投诉处理表
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS complaint_resolutions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            result VARCHAR(50) NOT NULL,
            remark TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE,
            FOREIGN KEY (admin_id) REFERENCES users(id) ON DELETE CASCADE
        )
    ''')
    
    # 创建索引以提高查询性能
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tasks_publisher ON tasks(publisher_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tasks_acceptor ON tasks(acceptor_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tasks_urgent ON tasks(is_urgent)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_transactions_user ON transactions(user_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_credit_history_user ON credit_history(user_id)')
    
    # 创建默认管理员账户（仅此一个账户）
    cursor.execute("SELECT id FROM users WHERE username = 'admin'")
    if not cursor.fetchone():
        admin_password_hash = hash_password('admin123')
        cursor.execute('''
            INSERT INTO users (username, password_hash, balance, credit_score, role)
            VALUES (?, ?, ?, ?, ?)
        ''', ('admin', admin_password_hash, 10000.00, 120, 'admin'))
    
    conn.commit()
    conn.close()
    print("✅ 数据库初始化完成")