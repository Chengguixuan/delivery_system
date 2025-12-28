import sqlite3
import os
import hashlib

DB_PATH = os.path.join(os.path.dirname(__file__), 'campus.db')

def get_db_connection():
    """获取数据库连接 - 最终优化版"""
    import sqlite3
    
    conn = sqlite3.connect(
        DB_PATH,
        timeout=30.0,
        isolation_level=None,  # 自动提交模式
        check_same_thread=True
    )
    conn.row_factory = sqlite3.Row
    
    # 立即设置优化参数
    try:
        # 强制使用WAL模式
        conn.execute('PRAGMA journal_mode=WAL')
        conn.execute('PRAGMA synchronous=NORMAL')
        conn.execute('PRAGMA busy_timeout=5000')
        conn.execute('PRAGMA cache_size=-2000')
        conn.execute('PRAGMA temp_store=MEMORY')
        conn.execute('PRAGMA foreign_keys=ON')
        
        # 立即检查点，清理WAL
        conn.execute('PRAGMA wal_checkpoint(PASSIVE)')
    except:
        pass
    
    return conn

def update_credit_score_safe(user_id, change, reason="", task_id=None):
    """安全更新信用分（确保在0-120范围内）"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        conn.execute('BEGIN IMMEDIATE')
        
        # 获取当前信用分
        cursor.execute("SELECT credit_score FROM users WHERE id = ?", (user_id,))
        user = cursor.fetchone()
        if not user:
            conn.rollback()
            return False, "用户不存在"
        
        current_score = user['credit_score']
        
        # 计算新信用分（确保在0-120范围内）
        new_score = current_score + change
        new_score = max(0, min(120, new_score))
        
        # 更新信用分
        cursor.execute("""
            UPDATE users SET credit_score = ? WHERE id = ?
        """, (new_score, user_id))
        
        conn.commit()
        return True, f"信用分更新: {current_score} → {new_score}"
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"信用分更新失败: {e}")
        return False, f"信用分更新失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def check_and_recover_credit_score(user_id):
    """检查并恢复信用分（每天+1，上限120）"""
    from datetime import datetime
    
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 获取用户信息
        cursor.execute("""
            SELECT credit_score, last_login_date 
            FROM users 
            WHERE id = ?
        """, (user_id,))
        
        user = cursor.fetchone()
        if not user:
            return False
        
        today = datetime.now().strftime('%Y-%m-%d')
        last_login_date = user['last_login_date']
        
        if last_login_date == today:
            return True
        
        # 恢复信用分（+1，但不超过120）
        cursor.execute("""
            UPDATE users 
            SET credit_score = MIN(120, credit_score + 1),
                last_login_date = ?
            WHERE id = ? AND (last_login_date IS NULL OR last_login_date != ?)
        """, (today, user_id, today))
        
        conn.commit()
        
        if cursor.rowcount > 0:
            print(f"用户{user_id}信用分恢复+1")
            return True
        else:
            return True
        
    except Exception as e:
        print(f"信用分恢复失败: {e}")
        return False
    finally:
        if conn:
            conn.close()

def hash_password(password):
    """简单的密码哈希函数"""
    return hashlib.sha256(password.encode()).hexdigest()

# 用户相关操作
def create_user(username, password):
    """创建新用户"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 验证用户名长度
        if len(username) < 3 or len(username) > 20:
            return False, "用户名长度需在3-20个字符之间"
        
        # 验证密码长度和格式
        if len(password) < 6:
            return False, "密码至少需要6位"
        # 检查是否包含字母和数字
        has_letter = any(c.isalpha() for c in password)
        has_digit = any(c.isdigit() for c in password)
        if not (has_letter and has_digit):
            return False, "密码必须包含字母和数字"
        
        password_hash = hash_password(password)
        
        cursor.execute("INSERT INTO users (username, password_hash) VALUES (?, ?)", 
                      (username, password_hash))
        
        conn.commit()
        conn.close()
        return True, "注册成功"
    except sqlite3.IntegrityError:
        return False, "用户名已存在"
    except Exception as e:
        return False, f"注册失败: {str(e)}"

def verify_user(username, password):
    """验证用户登录"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
        user = cursor.fetchone()
        
        conn.close()
        
        if user and user['password_hash'] == hash_password(password):
            # 检查用户是否被封禁
            if user['role'] == 'banned':
                return False, "账号已被封禁，请联系管理员", None
            
            # 每天登录恢复1信用分
            check_and_recover_credit_score(user['id'])
            
            # 重新获取用户数据
            updated_user = get_user_by_id(user['id'])
            
            user_data = {
                'id': updated_user['id'],
                'username': updated_user['username'],
                'role': updated_user['role'],
                'credit_score': updated_user['credit_score'],
                'balance': updated_user['balance']
            }
            return True, "登录成功", user_data
        else:
            return False, "用户名或密码错误", None
    except Exception as e:
        return False, f"登录失败: {str(e)}", None

# 任务相关操作
def create_task(title, description, price, location_from, location_to, deadline, publisher_id):
    """创建新任务"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查用户信用分是否≥80
        cursor.execute("SELECT credit_score FROM users WHERE id = ?", (publisher_id,))
        user = cursor.fetchone()
        
        if not user or user['credit_score'] < 80:
            return False, "信用分不足80分，无法发布任务"
        
        # 检查用户待接单任务数是否<5
        cursor.execute("""
            SELECT COUNT(*) as count FROM tasks 
            WHERE publisher_id = ? AND status = 'pending'
        """, (publisher_id,))
        task_count = cursor.fetchone()['count']
        
        if task_count >= 5:
            return False, "待接单任务数已达上限（最多5个）"
        
        cursor.execute("""
            INSERT INTO tasks (title, description, price, location_from, location_to, deadline, publisher_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (title, description, price, location_from, location_to, deadline, publisher_id))
        
        conn.commit()
        conn.close()
        return True, "任务发布成功"
    except Exception as e:
        return False, f"任务发布失败: {str(e)}"
def get_available_tasks(exclude_user_id=None):
    """获取所有可接取的任务（pending状态）"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 构建查询
        query = """
            SELECT t.*, u.username as publisher_name 
            FROM tasks t 
            LEFT JOIN users u ON t.publisher_id = u.id 
            WHERE t.status = 'pending'
        """
        
        params = []
        if exclude_user_id:
            query += " AND t.publisher_id != ?"  # 排除指定用户发布的任务
            params.append(exclude_user_id)
        
        query += " ORDER BY t.created_at DESC"
        
        cursor.execute(query, params)
        
        tasks = []
        for row in cursor.fetchall():
            task = dict(row)
            task['status_display'] = '待接取'  # 添加中文显示
            tasks.append(task)
        
        conn.close()
        return tasks
    except Exception as e:
        print(f"获取任务失败: {e}")
        return []

def get_task_by_id(task_id):
    """根据ID获取任务（完整信息）"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT 
                t.*,
                u1.username as publisher_name,
                u2.username as acceptor_name
            FROM tasks t 
            LEFT JOIN users u1 ON t.publisher_id = u1.id 
            LEFT JOIN users u2 ON t.acceptor_id = u2.id 
            WHERE t.id = ?
        """, (task_id,))
        
        task = cursor.fetchone()
        conn.close()
        
        if task:
            task = dict(task)
            # 添加中文状态显示
            status_mapping = {
                'pending': '待接取',
                'accepted': '已接取',
                'in_progress': '进行中',
                'completed': '已完成',
                'cancelled': '已取消',
                'complaint': '投诉中'
            }
            task['status_display'] = status_mapping.get(task['status'], task['status'])
            
            # 格式化时间
            if task.get('deadline'):
                # 将 "2024-01-01 12:00:00" 转为更友好的格式
                deadline_str = str(task['deadline'])
                if 'T' in deadline_str:
                    task['deadline_display'] = deadline_str.replace('T', ' ')[:16]
                else:
                    task['deadline_display'] = deadline_str[:16]
            
            if task.get('created_at'):
                created_str = str(task['created_at'])
                task['created_at_display'] = created_str[:16].replace('T', ' ')
        
        return task
    except Exception as e:
        print(f"获取任务详情失败: {e}")
        return None

def accept_task(task_id, acceptor_id):
    """接受任务"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查跑腿员信用分≥90
        cursor.execute("SELECT credit_score, balance FROM users WHERE id = ?", (acceptor_id,))
        acceptor = cursor.fetchone()
        
        if not acceptor or acceptor['credit_score'] < 90:
            conn.close()
            return False, "信用分不足90分，无法接取任务"
        
        # 获取任务信息
        cursor.execute("SELECT price, status FROM tasks WHERE id = ?", (task_id,))
        task = cursor.fetchone()
        
        if not task:
            conn.close()
            return False, "任务不存在"
        
        if task['status'] != 'pending':
            conn.close()
            return False, "任务已被接取"
        
        # 检查余额是否≥违约金（任务报酬×20%）
        penalty = task['price'] * 0.2
        if acceptor['balance'] < penalty:
            conn.close()
            return False, f"余额不足，需要至少{penalty:.2f}元作为保证金"
        
        # 更新任务状态
        cursor.execute("""
            UPDATE tasks 
            SET status = 'accepted', acceptor_id = ? 
            WHERE id = ? AND status = 'pending'
        """, (acceptor_id, task_id))
        
        if cursor.rowcount == 0:
            conn.close()
            return False, "任务已被他人接取"
        
        conn.commit()
        conn.close()
        return True, "任务接取成功"
    except Exception as e:
        return False, f"任务接取失败: {str(e)}"

def can_user_publish_task(user_id):
    """检查用户是否可以发布任务"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 检查信用分
    cursor.execute("SELECT credit_score FROM users WHERE id = ?", (user_id,))
    user = cursor.fetchone()
    
    if not user or user['credit_score'] < 80:
        conn.close()
        return False, "信用分不足80分"
    
    # 检查待接单任务数
    cursor.execute("""
        SELECT COUNT(*) as count FROM tasks 
        WHERE publisher_id = ? AND status = 'pending'
    """, (user_id,))
    task_count = cursor.fetchone()['count']
    
    conn.close()
    
    if task_count >= 5:
        return False, "待接单任务数已达上限（最多5个）"
    
    return True, "可以发布任务"

def get_user_tasks_as_publisher(user_id):
    """获取用户作为发布者的任务（添加中文状态）"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT t.*, u.username as acceptor_name 
        FROM tasks t 
        LEFT JOIN users u ON t.acceptor_id = u.id 
        WHERE t.publisher_id = ?
        ORDER BY t.created_at DESC
    """, (user_id,))
    
    tasks = []
    for row in cursor.fetchall():
        task = dict(row)
        # 添加中文状态显示
        task['status_display'] = translate_status(task['status'])
        # 格式化时间
        task = format_task_times(task)
        tasks.append(task)
    
    conn.close()
    return tasks

def get_user_tasks_as_acceptor(user_id):
    """获取用户作为接取者的任务（添加中文状态）"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("""
        SELECT t.*, u.username as publisher_name 
        FROM tasks t 
        JOIN users u ON t.publisher_id = u.id 
        WHERE t.acceptor_id = ?
        ORDER BY t.created_at DESC
    """, (user_id,))
    
    tasks = []
    for row in cursor.fetchall():
        task = dict(row)
        # 添加中文状态显示
        task['status_display'] = translate_status(task['status'])
        # 格式化时间
        task = format_task_times(task)
        tasks.append(task)
    
    conn.close()
    return tasks

def translate_status(status):
    """状态英文转中文"""
    status_mapping = {
        'pending': '待接取',
        'accepted': '已接取',
        'in_progress': '进行中',
        'completed': '已完成',
        'cancelled': '已取消',
        'cancelled_by_publisher': '发布者取消',
        'cancelled_by_acceptor': '接取者取消',
        'complaint': '投诉中',
        'waiting_confirm': '待确认'
    }
    return status_mapping.get(status, status)

def format_task_times(task):
    """格式化任务时间"""
    # 格式化创建时间
    if task.get('created_at'):
        created_str = str(task['created_at'])
        if 'T' in created_str:
            task['created_at_display'] = created_str.replace('T', ' ')[:16]
        else:
            task['created_at_display'] = created_str[:16]
    
    # 格式化截止时间
    if task.get('deadline'):
        deadline_str = str(task['deadline'])
        if 'T' in deadline_str:
            task['deadline_display'] = deadline_str.replace('T', ' ')[:16]
        else:
            task['deadline_display'] = deadline_str[:16]
    
    return task

def start_task(task_id, acceptor_id):
    """开始执行任务"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否属于该跑腿员且状态为accepted
        cursor.execute("""
            SELECT status, acceptor_id FROM tasks 
            WHERE id = ? AND acceptor_id = ? AND status = 'accepted'
        """, (task_id, acceptor_id))
        
        task = cursor.fetchone()
        if not task:
            conn.close()
            return False, "任务不存在或状态不正确"
        
        # 更新任务状态为in_progress
        cursor.execute("""
            UPDATE tasks 
            SET status = 'in_progress' 
            WHERE id = ? AND status = 'accepted'
        """, (task_id,))
        
        conn.commit()
        conn.close()
        return True, "任务已开始"
    except Exception as e:
        return False, f"开始任务失败: {str(e)}"
    
def complete_task(task_id, acceptor_id, proof_text=None, proof_image=None):
    """完成任务并提交凭证"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否属于该跑腿员且状态为in_progress
        cursor.execute("""
            SELECT status, acceptor_id, price, deadline, publisher_id FROM tasks 
            WHERE id = ? AND acceptor_id = ? AND status = 'in_progress'
        """, (task_id, acceptor_id))
        
        task = cursor.fetchone()
        if not task:
            return False, "任务不存在或状态不正确"
        
        # 验证凭证
        if not proof_text and not proof_image:
            return False, "请至少提供图片或文字描述中的一项"
        
        # 检查是否超时
        is_urgent = False
        penalty = 0.0
        publisher_id = task['publisher_id']
        
        if task['deadline']:
            from datetime import datetime
            deadline = datetime.fromisoformat(task['deadline'].replace('Z', '+00:00'))
            current_time = datetime.utcnow()
            
            if (current_time - deadline).total_seconds() > 600:
                is_urgent = True
                penalty = task['price'] * 0.2
                final_price = task['price'] - penalty
            else:
                final_price = task['price']
        else:
            final_price = task['price']
        
        # 更新任务状态
        cursor.execute("""
            UPDATE tasks 
            SET status = 'waiting_confirm', 
                proof_text = ?,
                proof_image = ?,
                final_price = ?
            WHERE id = ?
        """, (proof_text, proof_image, final_price, task_id))
        
        # 保存扣款记录
        if is_urgent and penalty > 0:
            cursor.execute("""
                INSERT INTO penalties (task_id, amount, reason) 
                VALUES (?, ?, '紧急订单超时')
            """, (task_id, penalty))
        
        # ✅ 修复：更新跑腿员信用分（+1分，因为完成了任务）
        credit_success, credit_msg = update_credit_score_safe(
            acceptor_id, 1,  # 跑腿员完成任务，+1分
            f"完成任务#{task_id}提交凭证",
            task_id
        )
        
        if not credit_success:
            print(f"[警告] 跑腿员信用分更新失败: {credit_msg}")
            # 记录日志但继续执行
        
        # 如果是紧急订单，扣除发布者信用分（-1分）
        if is_urgent:
            publisher_credit_success, publisher_msg = update_credit_score_safe(
                publisher_id, -1,  # 发布者设置不合理时间，-1分
                f"任务#{task_id}超时紧急订单",
                task_id
            )
            
            if not publisher_credit_success:
                print(f"[警告] 发布者信用分更新失败: {publisher_msg}")
        
        conn.commit()
        
        message = "完成凭证已提交，等待对方确认"
        if is_urgent:
            message += f"，因超时扣除违约金{penalty:.2f}元"
        
        return True, message
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"完成任务失败: {e}")
        import traceback
        traceback.print_exc()
        return False, f"完成任务失败: {str(e)}"
    finally:
        if conn:
            conn.close()
    
def confirm_task_completion_simple(task_id, publisher_id):
    """简化的确认完成任务函数 - 避免复杂事务"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 1. 先检查任务状态（不加锁）
        cursor.execute("""
            SELECT status, publisher_id, acceptor_id, 
                   COALESCE(final_price, price) as amount
            FROM tasks 
            WHERE id = ?
        """, (task_id,))
        
        task = cursor.fetchone()
        
        if not task:
            return False, "任务不存在"
        
        # 验证状态
        if task['status'] != 'waiting_confirm':
            return False, f"任务状态不正确（当前：{task['status']}）"
        
        if task['publisher_id'] != publisher_id:
            return False, "无权确认此任务"
        
        acceptor_id = task['acceptor_id']
        amount = task['amount']
        
        if not acceptor_id:
            return False, "任务没有接取者"
        
        # 2. 检查发布者余额
        cursor.execute("SELECT balance FROM users WHERE id = ?", (publisher_id,))
        publisher = cursor.fetchone()
        
        if not publisher or publisher['balance'] < amount:
            return False, f"余额不足（需要：{amount:.2f}，当前：{publisher['balance']:.2f}）"
        
        # 3. 开始事务
        cursor.execute('BEGIN')
        
        # 4. 更新任务状态（原子操作）
        cursor.execute("""
            UPDATE tasks 
            SET status = 'completed'
            WHERE id = ? AND status = 'waiting_confirm'
        """, (task_id,))
        
        if cursor.rowcount == 0:
            conn.rollback()
            return False, "任务状态已变化，请刷新重试"
        
        # 5. 资金转账
        cursor.execute("""
            UPDATE users 
            SET balance = balance - ? 
            WHERE id = ?
        """, (amount, publisher_id))
        
        cursor.execute("""
            UPDATE users 
            SET balance = balance + ? 
            WHERE id = ?
        """, (amount, acceptor_id))
        
        # 6. 提交事务
        conn.commit()
        
        # 7. 更新信用分（独立操作，不阻塞主流程）
        try:
            # 发布者+1分
            update_credit_score_safe(publisher_id, 1, f"确认任务#{task_id}完成")
            # 跑腿员+2分
            update_credit_score_safe(acceptor_id, 2, f"任务#{task_id}完成确认")
        except Exception as credit_error:
            # 信用分更新失败不影响主要业务
            print(f"信用分更新失败（非关键）: {credit_error}")
        
        return True, "订单确认成功，资金已转账"
        
    except sqlite3.OperationalError as e:
        if conn:
            conn.rollback()
        return False, "数据库繁忙，请稍后重试"
    except Exception as e:
        if conn:
            conn.rollback()
        return False, f"系统错误: {str(e)}"
    finally:
        if conn:
            conn.close()

def file_complaint(task_id, publisher_id):
    """发起投诉"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否属于该发布者且状态为waiting_confirm
        cursor.execute("""
            SELECT status, publisher_id FROM tasks 
            WHERE id = ? AND publisher_id = ? AND status = 'waiting_confirm'
        """, (task_id, publisher_id))
        
        task = cursor.fetchone()
        if not task:
            conn.close()
            return False, "任务不存在或状态不正确"
        
        # 更新任务状态为complaint
        cursor.execute("""
            UPDATE tasks 
            SET status = 'complaint' 
            WHERE id = ? AND status = 'waiting_confirm'
        """, (task_id,))
        
        conn.commit()
        conn.close()
        return True, "投诉已提交，等待管理员处理"
    except Exception as e:
        return False, f"提交投诉失败: {str(e)}"

def get_all_users(limit=100, offset=0):
    """获取所有用户列表"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, role, balance, credit_score, 
               created_at, 
               (SELECT COUNT(*) FROM tasks WHERE publisher_id = users.id) as published_tasks,
               (SELECT COUNT(*) FROM tasks WHERE acceptor_id = users.id) as accepted_tasks
        FROM users 
        ORDER BY id DESC 
        LIMIT ? OFFSET ?
    ''', (limit, offset))
    users = cursor.fetchall()
    conn.close()
    return users

def get_user_by_id(user_id):
    """根据ID获取用户详细信息"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, username, role, balance, credit_score, created_at,
               (SELECT COUNT(*) FROM tasks WHERE publisher_id = users.id) as published_tasks,
               (SELECT COUNT(*) FROM tasks WHERE acceptor_id = users.id) as accepted_tasks
        FROM users 
        WHERE id = ?
    ''', (user_id,))
    user = cursor.fetchone()
    conn.close()
    return user

def update_user_balance(user_id, amount, admin_id, reason=""):
    """管理员调整用户余额"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    try:
        # 更新用户余额
        cursor.execute('UPDATE users SET balance = balance + ? WHERE id = ?', (amount, user_id))
        
        # 记录资金流水
        cursor.execute('''
            INSERT INTO transactions (user_id, amount, type, description, admin_id, created_at)
            VALUES (?, ?, ?, ?, ?, datetime('now'))
        ''', (user_id, amount, 'admin_adjustment', reason, admin_id))
        
        conn.commit()
        return True
    except Exception as e:
        conn.rollback()
        print(f"更新用户余额失败: {e}")
        return False
    finally:
        conn.close()

def get_all_complaints():
    """获取所有投诉"""
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT 
                t.id as task_id,
                t.title,
                t.price,
                t.proof_text,        -- 改为 proof_text（完成证明）
                t.proof_image,       -- 改为 proof_image（完成证明图片）
                t.status,
                u1.username as publisher_name,
                u2.username as acceptor_name,
                t.created_at as complaint_time
            FROM tasks t
            LEFT JOIN users u1 ON t.publisher_id = u1.id
            LEFT JOIN users u2 ON t.acceptor_id = u2.id
            WHERE t.status = 'complaint'
            ORDER BY t.created_at DESC
        ''')
        
        complaints = cursor.fetchall()
        conn.close()
        return complaints
    except Exception as e:
        print(f"获取投诉列表失败: {e}")
        return []

def resolve_complaint(task_id, admin_id, result, credit_adjustment_publisher=0, 
                     credit_adjustment_acceptor=0, remark=""):
    """处理投诉 - 简化版（只调整信用分，不处理资金）"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    try:
        # 1. 首先获取任务信息（不能少！）
        cursor.execute('''
            SELECT publisher_id, acceptor_id, price 
            FROM tasks WHERE id = ?
        ''', (task_id,))
        task = cursor.fetchone()
        
        if not task:
            return False
        
        publisher_id = task['publisher_id']
        acceptor_id = task['acceptor_id']
        price = task['price']
        
        # 2. 根据处理结果更新任务状态
        if result == 'refund_publisher':
            # 发布者赢：任务取消，不结算
            new_status = 'cancelled'
        elif result == 'pay_acceptor':
            # 跑腿员赢：标记为已完成（自动结算）
            new_status = 'completed'
            
            # 3. 如果是跑腿员赢，进行资金结算
            cursor.execute('''
                UPDATE users SET balance = balance - ? WHERE id = ?
            ''', (price, publisher_id))
            
            cursor.execute('''
                UPDATE users SET balance = balance + ? WHERE id = ?
            ''', (price, acceptor_id))
            
            # 记录交易
            cursor.execute('''
                INSERT INTO transactions (user_id, amount, type, description, admin_id, task_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
            ''', (acceptor_id, price, 'complaint_payment', remark, admin_id, task_id))
            
        else:
            # 默认状态
            new_status = 'completed'
        
        # 4. 更新任务状态
        cursor.execute('UPDATE tasks SET status = ? WHERE id = ?', 
                      (new_status, task_id))
        
        # 5. 调整信用分
        if credit_adjustment_publisher != 0:
            cursor.execute('UPDATE users SET credit_score = credit_score + ? WHERE id = ?', 
                          (credit_adjustment_publisher, publisher_id))
        
        if credit_adjustment_acceptor != 0:
            cursor.execute('UPDATE users SET credit_score = credit_score + ? WHERE id = ?', 
                          (credit_adjustment_acceptor, acceptor_id))
        
        # 6. 记录投诉处理（保持原有逻辑）
        cursor.execute('''
            INSERT INTO complaint_resolutions (task_id, admin_id, result, 
                                              credit_adjustment_publisher, credit_adjustment_acceptor, 
                                              remark, created_at)
            VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
        ''', (task_id, admin_id, result, credit_adjustment_publisher, 
              credit_adjustment_acceptor, remark))
        
        conn.commit()
        return True
        
    except Exception as e:
        conn.rollback()
        print(f"处理投诉失败: {e}")
        import traceback
        traceback.print_exc()
        return False
    finally:
        conn.close()

def get_all_tasks_paginated(limit=100, offset=0):
    """获取所有任务"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT 
            t.*,
            u1.username as publisher_name,
            u2.username as acceptor_name
        FROM tasks t
        LEFT JOIN users u1 ON t.publisher_id = u1.id
        LEFT JOIN users u2 ON t.acceptor_id = u2.id
        ORDER BY t.created_at DESC
        LIMIT ? OFFSET ?
    ''', (limit, offset))
    tasks = cursor.fetchall()
    conn.close()
    return tasks

def get_recent_transactions(limit=50):
    """获取最近的交易记录"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT 
            t.*,
            u.username
        FROM transactions t
        LEFT JOIN users u ON t.user_id = u.id
        ORDER BY t.created_at DESC
        LIMIT ?
    ''', (limit,))
    transactions = cursor.fetchall()
    conn.close()
    return transactions

def init_db():
    """初始化数据库，创建所有表"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # ========== 第一个函数的核心内容 ==========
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
            last_login_date DATE DEFAULT NULL  -- 新增字段
        )
    """)
    
    # 创建任务表
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            price REAL NOT NULL,
            location_from TEXT NOT NULL,
            location_to TEXT NOT NULL,
            deadline TEXT,
            status TEXT DEFAULT 'pending',
            publisher_id INTEGER NOT NULL,
            acceptor_id INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (publisher_id) REFERENCES users (id),
            FOREIGN KEY (acceptor_id) REFERENCES users (id)
        )
    """)
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS penalties (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            amount DECIMAL(10, 2) NOT NULL,
            reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES tasks(id)
        )
    ''')
    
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
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (admin_id) REFERENCES users(id),
            FOREIGN KEY (task_id) REFERENCES tasks(id)
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS complaint_resolutions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            result VARCHAR(50) NOT NULL,
            credit_adjustment_publisher INTEGER DEFAULT 0,
            credit_adjustment_acceptor INTEGER DEFAULT 0,
            remark TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (task_id) REFERENCES tasks(id),
            FOREIGN KEY (admin_id) REFERENCES users(id)
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS admin_actions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            admin_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            action_type VARCHAR(50) NOT NULL,
            reason TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (admin_id) REFERENCES users(id),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
    ''')
    
    # 创建管理员用户（如果不存在）
    cursor.execute("SELECT id FROM users WHERE username = 'admin'")
    admin_exists = cursor.fetchone()
    
    if not admin_exists:
        admin_password_hash = hashlib.sha256('admin123'.encode()).hexdigest()
        cursor.execute('''
            INSERT INTO users (username, password_hash, balance, credit_score, role)
            VALUES (?, ?, ?, ?, ?)
        ''', ('admin', admin_password_hash, 10000.00, 120, 'admin'))
    
    conn.commit()
    conn.close()

def cancel_task_by_acceptor(task_id, acceptor_id):
    """跑腿员取消/放弃任务（已接单但未开始）"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否由该跑腿员接单，状态为accepted
        cursor.execute("""
            SELECT status, publisher_id, acceptor_id, price
            FROM tasks
            WHERE id = ? AND acceptor_id = ? AND status = 'accepted'
        """, (task_id, acceptor_id))
        
        task = cursor.fetchone()
        if not task:
            return False, "任务不存在或状态不正确"
        
        # 计算加价后的价格（原价 + 20%）
        original_price = task['price']
        increased_price = original_price * 1.2
        
        cursor.execute("""
            UPDATE tasks SET status = 'cancelled_by_acceptor' WHERE id = ?
        """, (task_id,))
        
        # 信用分扣减：跑腿员-3分
        success, msg = update_credit_score_safe(
            acceptor_id, -3,
            f"取消任务#{task_id}（跑腿员）",
            task_id
        )
        
        if not success:
            conn.rollback()
            return False, msg
        
        cursor.execute("""
            UPDATE tasks 
            SET status = 'pending', 
                acceptor_id = NULL,
                price = ?
            WHERE id = ?
        """, (increased_price, task_id))
        
        conn.commit()
        return True, f"任务放弃成功，信用分-3，任务已重新发布（价格从{original_price:.1f}元涨到{increased_price:.1f}元）"
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"跑腿员取消任务失败: {e}")
        return False, f"取消失败: {str(e)}"
    finally:
        if conn:
            conn.close()


def cancel_task_by_publisher(task_id, publisher_id):
    """发布者取消任务（已接单但未开始）"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否属于该发布者，状态为accepted
        cursor.execute("""
            SELECT status, publisher_id, acceptor_id, price
            FROM tasks
            WHERE id = ? AND publisher_id = ? AND status = 'accepted'
        """, (task_id, publisher_id))

        task = cursor.fetchone()
        if not task:
            return False, "任务不存在或状态不正确"
        
        cursor.execute("""
            UPDATE tasks SET status = 'cancelled_by_publisher' WHERE id = ?
        """, (task_id,))
        
        # 信用分扣减：发布者-1分
        success, msg = update_credit_score_safe(
            publisher_id, -1,
            f"取消任务#{task_id}（发布者）",
            task_id
        )
        
        if not success:
            conn.rollback()
            return False, msg
        
        conn.commit()
        return True, "任务取消成功，信用分-1"
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"发布者取消任务失败: {e}")
        return False, f"取消失败: {str(e)}"
    finally:
        if conn:
            conn.close()

def revoke_task(task_id, publisher_id):
    """撤销已发布但未被接取的任务（待接取状态）"""
    conn = None
    try:
        conn = get_db_connection()
        cursor = conn.cursor()
        
        # 检查任务是否属于该发布者，状态为pending
        cursor.execute("""
            SELECT status, publisher_id
            FROM tasks
            WHERE id = ? AND publisher_id = ? AND status = 'pending'
        """, (task_id, publisher_id))
        
        task = cursor.fetchone()
        if not task:
            return False, "任务不存在或状态不正确"
        
        # 删除任务
        cursor.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        
        conn.commit()
        return True, "任务撤销成功"
        
    except Exception as e:
        if conn:
            conn.rollback()
        print(f"撤销任务失败: {e}")
        return False, f"撤销失败: {str(e)}"
    finally:
        if conn:
            conn.close()