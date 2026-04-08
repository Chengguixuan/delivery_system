from datetime import datetime, timedelta
from functools import wraps
import base64
import sqlite3
import math
import threading
import time

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for

import database as db

app = Flask(__name__)
app.secret_key = 'campus_delivery_system_secret_key_2025'
app.config['PERMANENT_SESSION_LIFETIME'] = 3600
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB文件上传限制

STATUS_DISPLAY = {
    'pending': '待接单',
    'accepted': '已接单',
    'in_progress': '进行中',
    'pending_confirmation': '待确认',
    'completed': '已完成',
    'cancelled': '已取消',
    'cancelled_by_publisher': '已取消（发布者）',
    'cancelled_by_acceptor': '已取消（跑腿员）',
    'complaint': '投诉中',
    'complaint_supported': '投诉成立',
    'complaint_rejected': '投诉驳回'
}

def get_status_display(status):
    """获取状态显示文本"""
    return STATUS_DISPLAY.get(status, status)

def get_db_connection():
    """获取数据库连接"""
    conn = sqlite3.connect('campus.db')
    conn.row_factory = sqlite3.Row
    return conn

def admin_required(f):
    """管理员权限验证装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('请先登录')
            return redirect(url_for('show_login'))
        
        if session.get('role') != 'admin':
            flash('需要管理员权限')
            return redirect(url_for('home'))
        
        return f(*args, **kwargs)
    return decorated_function


def login_required(f):
    """登录验证装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('请先登录')
            return redirect(url_for('show_login'))
        return f(*args, **kwargs)
    return decorated_function


def credit_score_required(min_score, action_name):
    """信用分检查装饰器"""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if 'user_id' not in session:
                return jsonify({'success': False, 'message': '请先登录'})
            
            user_data = db.get_user_by_id(session['user_id'])
            if not user_data:
                return jsonify({'success': False, 'message': '用户不存在'})
            
            current_score = user_data['credit_score']
            if current_score < min_score:
                messages = {
                    'publish_task': f'信用分不足{min_score}，无法发布新任务',
                    'accept_task': f'信用分不足{min_score}，无法接取任务',
                    'cancel_task': f'信用分不足{min_score}，无法取消已接单的任务'
                }
                return jsonify({
                    'success': False, 
                    'message': messages.get(action_name, f'信用分不足{min_score}')
                })
            
            return f(*args, **kwargs)
        return decorated_function
    return decorator

def calculate_overtime_penalty(original_price, deadline_str, completion_time=None):
    if completion_time is None:
        completion_time = datetime.now()
    
    if 'T' in deadline_str:
        deadline_str = deadline_str.replace('T', ' ')

    deadline = datetime.strptime(deadline_str, '%Y-%m-%d %H:%M')
    
    # 检查是否超时10分钟
    time_diff_minutes = (completion_time - deadline).total_seconds() / 60
    
    if time_diff_minutes > 10:
        # 罚款：报酬的20%，向上取整到元
        penalty = math.ceil(original_price * 0.2)
        final_price = original_price - penalty
        return final_price, penalty, True
    
    # 没有超时
    return original_price, 0, False


def validate_task_data(title, description, price, deadline):
    """验证任务数据"""
    errors = []
    
    if not title or len(title.strip()) < 2:
        errors.append("任务标题至少2个字符")
    
    if not description or len(description.strip()) < 10:
        errors.append("任务描述至少10个字符")
    
    try:
        price_val = float(price)
        if price_val <= 0:
            errors.append("报酬必须大于0")
    except ValueError:
        errors.append("报酬格式不正确")
    
    try:
        deadline_dt = datetime.strptime(deadline, '%Y-%m-%d %H:%M')
        if deadline_dt <= datetime.now():
            errors.append("截止时间必须在未来")
    except ValueError:
        errors.append("截止时间格式不正确，请使用 YYYY-MM-DD HH:MM 格式")
    
    return errors

def can_user_publish_task(user_id):
    """检查用户是否可以发布任务（信用分和任务数量限制）"""
    user_data = db.get_user_by_id(user_id)
    if not user_data:
        return False, "用户不存在"
    
    # 检查信用分
    if user_data['credit_score'] < 80:
        return False, "信用分不足80，无法发布新任务"
    
    # 检查待接单任务数量
    pending_count = db.count_user_pending_tasks(user_id)
    if pending_count >= 5:
        return False, "待接单任务数已达上限（最多5个）"
    
    return True, "可以发布任务"


def check_accept_task_conditions(user_id, task_price):
    """检查接单条件（信用分和余额）"""
    user_data = db.get_user_by_id(user_id)
    if not user_data:
        return False, "用户不存在"
    
    # 检查信用分
    if user_data['credit_score'] < 90:
        return False, "信用分不足90，无法接取任务"
    
    # 检查余额是否足够支付违约金
    # 违约金 = 任务报酬 × 20%，向上取整到"元"
    penalty = math.ceil(task_price * 0.2)
    if user_data['balance'] < penalty:
        return False, f"余额不足，需要至少{penalty:.2f}元作为违约金"
    
    return True, "可以接单"


# ====== 后台定时任务 ======
def auto_confirm_worker():
    """后台工作线程，自动确认超过24小时的订单"""
    while True:
        time.sleep(60)  # 每分钟检查一次
        try:
            settled_count = db.auto_confirm_pending_orders()
            if settled_count > 0:
                print(f"[自动结算] 成功结算{settled_count}个超时订单")
        except Exception as e:
            print(f"[自动结算] 错误: {e}")

def auto_cancel_expired_worker():
    """后台工作线程，自动取消已过期的任务"""
    while True:
        time.sleep(300)  # 每5分钟检查一次
        try:
            # 1. 取消已过截止时间的待接单任务
            expired_count = db.auto_cancel_expired_pending_tasks()
            if expired_count > 0:
                print(f"[自动取消过期] 成功取消{expired_count}个已过期任务")
            
            # 2. 取消超时未开始的任务（原有的）
            overtime_count = db.auto_cancel_overtime_tasks()
            if overtime_count > 0:
                print(f"[自动取消超时] 成功取消{overtime_count}个超时未开始的任务")
                
        except Exception as e:
            print(f"[自动取消] 错误: {e}")


# ====== 启动后台线程 ======
def start_background_tasks():
    """启动后台定时任务"""
    # 自动结算线程（24小时自动确认）
    confirm_thread = threading.Thread(target=auto_confirm_worker, daemon=True)
    confirm_thread.start()
    
    # 自动取消线程（过期和超时未开始）
    cancel_thread = threading.Thread(target=auto_cancel_expired_worker, daemon=True)
    cancel_thread.start()


# ====== 用户管理模块 (3.1) ======
@app.route('/')
def home():
    """首页"""
    if 'user_id' in session:
        if session.get('role') == 'admin':
            return redirect(url_for('admin_dashboard'))
        return render_template('index.html', 
                             is_logged_in=True,
                             username=session.get('username'))
    return render_template('index.html', is_logged_in=False)


@app.route('/login')
def show_login():
    """显示登录页面"""
    if 'user_id' in session:
        return redirect(url_for('home'))
    return render_template('login.html')


@app.route('/register')
def show_register():
    """显示注册页面"""
    if 'user_id' in session:
        return redirect(url_for('home'))
    return render_template('register.html')


@app.route('/api/login', methods=['POST'])
def api_login():
    """用户登录API"""
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    
    if not username or not password:
        return jsonify({'success': False, 'message': '用户名和密码不能为空'})
    
    success, message, user_data = db.verify_user(username, password)
    
    if success:
        session['user_id'] = user_data['id']
        session['username'] = user_data['username']
        session['role'] = user_data['role']
        session['credit_score'] = user_data['credit_score']
        session['balance'] = user_data['balance']
        session.permanent = True
    
    return jsonify({'success': success, 'message': message})


@app.route('/api/register', methods=['POST'])
def api_register():
    """用户注册API"""
    data = request.get_json()
    username = data.get('username', '').strip()
    password = data.get('password', '')
    
    if not username or not password:
        return jsonify({'success': False, 'message': '用户名和密码不能为空'})
    
    if len(username) < 3 or len(username) > 20:
        return jsonify({'success': False, 'message': '用户名长度必须在3-20个字符之间'})
    
    if len(password) < 6:
        return jsonify({'success': False, 'message': '密码至少6位'})
    
    # 检查密码是否包含字母和数字
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    if not (has_letter and has_digit):
        return jsonify({'success': False, 'message': '密码必须包含字母和数字'})
    
    success, message = db.create_user(username, password)
    
    if success:
        # 自动登录
        login_success, login_message, user_data = db.verify_user(username, password)
        if login_success:
            session['user_id'] = user_data['id']
            session['username'] = user_data['username']
            session['role'] = user_data['role']
            session['credit_score'] = user_data['credit_score']
            session['balance'] = user_data['balance']
            session.permanent = True
    
    return jsonify({'success': success, 'message': message})


@app.route('/logout')
def logout():
    """退出登录"""
    session.clear()
    flash('您已成功退出登录')
    return redirect(url_for('home'))


@app.route('/profile')
@login_required
def profile():
    """个人中心 - 3.1.3 个人信息查看"""
    user_data = db.get_user_by_id(session['user_id'])
    if not user_data:
        session.clear()
        flash('用户信息不存在，请重新登录')
        return redirect(url_for('show_login'))
    
    # 获取用户的任务统计
    pending_count = db.count_user_pending_tasks(session['user_id'])
    
    return render_template('profile.html', 
                         user=user_data,
                         pending_task_count=pending_count)


# ====== 任务管理模块 (3.2) ======
@app.route('/task_hall')
@login_required
def task_hall():
    """任务大厅 - 3.2.2 浏览与筛选任务"""
    # 获取筛选参数
    min_price = request.args.get('min_price', '')
    max_price = request.args.get('max_price', '')
    deadline = request.args.get('deadline', '')  # 改为单个截止日期
    sort_by = request.args.get('sort', 'urgent_deadline')  # 排序参数
    
    # 获取用户信用分，用于接单权限检查
    user_data = db.get_user_by_id(session['user_id'])
    can_accept = user_data['credit_score'] >= 90 if user_data else False
    
    # 获取已排序和筛选的任务
    tasks = db.get_available_tasks_sorted(
        exclude_user_id=session['user_id'],
        min_price=float(min_price) if min_price else None,
        max_price=float(max_price) if max_price else None,
        deadline=deadline if deadline else None,  # 传递单个截止日期
        sort_by=sort_by  # 传递排序参数
    )
    
    return render_template('task_hall.html', 
                         tasks=tasks,
                         can_accept=can_accept,
                         current_filters={
                             'min_price': min_price,
                             'max_price': max_price,
                             'deadline': deadline,
                             'sort': sort_by
                         })

@app.route('/create_task')
@login_required
def create_task_page():
    """显示发布任务页面"""
    # 前置校验：信用分和待接单任务数
    can_publish, message = can_user_publish_task(session['user_id'])
    
    if not can_publish:
        flash(message)
        return redirect(url_for('profile'))  # 跳转到个人中心
    
    # 渲染发布任务页面
    return render_template('create_task.html')

@app.route('/api/create_task', methods=['POST'])
@login_required
def api_create_task():
    """发布任务API - 3.2.1 发布跑腿任务"""
    # 前置校验（这是必须的，根据3.2.1业务规则）
    can_publish, message = can_user_publish_task(session['user_id'])
    if not can_publish:
        return jsonify({'success': False, 'message': message})
    
    data = request.get_json()
    
    try:
        # 只做最基本的必填字段检查
        title = data.get('title', '').strip()
        description = data.get('description', '').strip()
        base_price = float(data.get('price', 0))  # 这是基础价格
        location_from = data.get('location_from', '')
        location_to = data.get('location_to', '')
        deadline = data.get('deadline', '')
        is_urgent_str = data.get('is_urgent', 'false')
        is_urgent = is_urgent_str.lower() == 'true' if isinstance(is_urgent_str, str) else bool(is_urgent_str)
        task_type = data.get('task_type', '代买+代送')
        
        if not title or not description or not location_from or not location_to or not deadline:
            return jsonify({'success': False, 'message': '请填写所有必填项'})
        
        if base_price <= 0:
            return jsonify({'success': False, 'message': '价格必须大于0'})
        
        # 调用数据库函数（传入基础价格，让数据库自己计算最终价格）
        success, message = db.create_task(
            title=title,
            description=description,
            price=base_price,  # 基础价格
            location_from=location_from,
            location_to=location_to,
            deadline=deadline,
            publisher_id=session['user_id'],
            is_urgent=is_urgent,
            task_type=task_type
        )
        
        return jsonify({'success': success, 'message': message})
        
    except ValueError:
        return jsonify({'success': False, 'message': '价格格式错误'})
    except Exception as e:
        return jsonify({'success': False, 'message': f'发布失败：{str(e)}'})


@app.route('/api/task/<int:task_id>/accept', methods=['POST'])
@login_required
def api_accept_task(task_id):
    """接取任务API - 3.2.3 接取任务"""
    # 获取任务信息
    task = db.get_task_by_id(task_id)
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'})
    
    # 检查任务状态
    if task['status'] != 'pending':
        return jsonify({'success': False, 'message': '任务已被接取或取消'})
    
    # 检查是否是自己发布的任务
    if task['publisher_id'] == session['user_id']:
        return jsonify({'success': False, 'message': '不能接取自己发布的任务'})
    
    # 检查接单条件
    can_accept, message = check_accept_task_conditions(session['user_id'], task['price'])
    if not can_accept:
        return jsonify({'success': False, 'message': message})
    
    # 接取任务（数据库层面有行级锁防止并发）
    success, message = db.accept_task(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})


# ====== 订单管理模块 (3.3) ======
@app.route('/my_tasks')
@login_required
def my_tasks():
    # 获取状态筛选参数
    status_filter = request.args.get('status', 'all')
    task_type = request.args.get('task_type', 'all')  # published 或 accepted
    
    published_tasks = []
    accepted_tasks = []
    
    # 根据筛选条件获取任务
    if task_type in ['all', 'published']:
        published_tasks = db.get_user_tasks_as_publisher(
            session['user_id'], 
            status_filter if status_filter != 'all' else None
        )
    
    if task_type in ['all', 'accepted']:
        accepted_tasks = db.get_user_tasks_as_acceptor(
            session['user_id'], 
            status_filter if status_filter != 'all' else None
        )
    
    # 修复：为所有任务添加状态显示文本
    for task in published_tasks:
        task['status_display'] = get_status_display(task['status'])
    
    for task in accepted_tasks:
        task['status_display'] = get_status_display(task['status'])
    
    return render_template('my_tasks.html', 
                         published_tasks=published_tasks,
                         accepted_tasks=accepted_tasks,
                         current_filters={
                             'status': status_filter,
                             'task_type': task_type
                         })

@app.route('/api/task/<int:task_id>/start', methods=['POST'])
@login_required
def api_start_task(task_id):
    """开始任务API - 3.3.1 开始任务"""
    success, message = db.start_task(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})


@app.route('/api/task/<int:task_id>/complete', methods=['POST'])
@login_required
def api_complete_task(task_id):
    """完成任务API - 3.3.2 完成任务"""
    try:
        proof_text = request.form.get('proof_text', '').strip()
        proof_image = ''
        
        # 处理图片上传
        if 'proof_image' in request.files:
            image_file = request.files['proof_image']
            if image_file and image_file.filename != '':
                # 检查文件类型
                allowed_extensions = {'png', 'jpg', 'jpeg', 'gif'}
                if '.' in image_file.filename and image_file.filename.rsplit('.', 1)[1].lower() in allowed_extensions:
                    image_data = image_file.read()
                    if len(image_data) <= 5 * 1024 * 1024:  # 5MB限制
                        proof_image = f"data:{image_file.mimetype};base64,{base64.b64encode(image_data).decode('utf-8')}"
        
        # 检查是否有凭证
        if not proof_text and not proof_image:
            return jsonify({'success': False, 'message': '请至少提供图片或文字描述中的一项'})
        
        # 获取任务信息
        task = db.get_task_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'})
        
        # 检查是否为跑腿员本人
        if task['acceptor_id'] != session['user_id']:
            return jsonify({'success': False, 'message': '无权操作此任务'})
        
        # 检查订单状态
        if task['status'] != 'in_progress':
            return jsonify({'success': False, 'message': '任务状态不正确'})
        
        # 计算超时罚款（所有订单统一规则：超过期望完成时间10分钟罚款20%）
        final_price, penalty, is_overtime = calculate_overtime_penalty(
            task['price'], 
            task['deadline']
        )
        
        # 保存完成凭证并更新订单状态
        success, message = db.complete_task_with_penalty(
            task_id=task_id,
            acceptor_id=session['user_id'],
            proof_text=proof_text,
            proof_image=proof_image,
            final_price=final_price,
            penalty=penalty
        )
        
        if success:
            full_message = "完成凭证已提交，等待对方确认。"
            if penalty > 0:
                full_message += f" 因超时10分钟以上，违约金{penalty:.2f}元已扣除。"
            return jsonify({'success': True, 'message': full_message})
        else:
            return jsonify({'success': False, 'message': message})

    except Exception as e:
        return jsonify({'success': False, 'message': f'服务器处理失败: {str(e)}'})


@app.route('/api/task/<int:task_id>/confirm', methods=['POST'])
@login_required
def api_confirm_task(task_id):
    """确认订单完成API - 3.3.3 确认订单完成"""
    success, message = db.confirm_task_completion(task_id, session['user_id'])
    
    if success:
        # 更新session中的余额和信用分信息
        user_data = db.get_user_by_id(session['user_id'])
        session['balance'] = user_data['balance']
        session['credit_score'] = user_data['credit_score']
    
    return jsonify({'success': success, 'message': message})


@app.route('/api/task/<int:task_id>/revoke', methods=['POST'])
@login_required
def revoke_task(task_id):
    """撤销任务API - 撤销待接取状态的任务"""
    success, message = db.revoke_task(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})


@app.route('/api/task/<int:task_id>/cancel_by_publisher', methods=['POST'])
@login_required
def api_cancel_by_publisher(task_id):
    """发布者取消任务API"""
    # 检查用户信用分
    user_data = db.get_user_by_id(session['user_id'])
    if user_data['credit_score'] < 80:
        return jsonify({'success': False, 'message': '信用分不足80，无法取消已接单的任务'})
    
    success, message = db.cancel_task_by_publisher(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})


@app.route('/api/task/<int:task_id>/cancel_by_acceptor', methods=['POST'])
@login_required
def api_cancel_by_acceptor(task_id):
    """跑腿员取消/放弃任务API"""
    success, message = db.cancel_task_by_acceptor(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})


@app.route('/api/task/<int:task_id>/complaint', methods=['POST'])
@login_required
def api_complaint_task(task_id):
    """投诉API - 3.3.3 发起投诉"""
    data = request.get_json()
    complaint_reason = data.get('reason', '').strip() if data else ''
    
    if not complaint_reason:
        return jsonify({'success': False, 'message': '请输入投诉原因'})
    
    success, message = db.file_complaint(task_id, session['user_id'], complaint_reason)
    return jsonify({'success': success, 'message': message})


# ====== 信用与资金管理模块 (3.4) ======
@app.route('/api/credit/rules')
@login_required
def credit_rules():
    """获取信用分规则API - 3.4.1 信用分系统"""
    rules = {
        'initial_score': 100,
        'min_score': 0,
        'max_score': 120,
        'rules': {
            'add': {
                'publisher_complete': {
                    'score': 1,
                    'description': '作为发布者成功完成一个订单'
                },
                'acceptor_complete': {
                    'score': 2,
                    'description': '作为跑腿员成功完成一个订单'
                }
            },
            'deduct': {
                'publisher_cancel': {
                    'score': 1,
                    'description': '作为发布者取消一个"已接单但未开始"的订单'
                },
                'acceptor_cancel': {
                    'score': 3,
                    'description': '作为跑腿员取消一个"已接单但未开始"的订单（放弃订单）'
                },
                'complaint_established': {
                    'score': 5,
                    'description': '跑腿员承接的订单被投诉，且投诉成立'
                },
                'complaint_rejected': {
                    'score': 1,
                    'description': '发布者发起投诉，但投诉被管理员驳回'
                }
            }
        },
        'permissions': {
            'accept_task': {
                'min_score': 90,
                'description': '接取新任务'
            },
            'publish_task': {
                'min_score': 80,
                'description': '发布任务（无限制）'
            },
            'cancel_accepted_task': {
                'min_score': 80,
                'description': '取消已接单状态的任务'
            }
        }
    }
    return jsonify({'success': True, 'rules': rules})


@app.route('/api/transactions')
@login_required
def api_transactions():
    """获取用户交易记录"""
    transactions = db.get_user_transactions(session['user_id'])
    return jsonify({'success': True, 'transactions': transactions})


# ====== 管理员模块 ======
@app.route('/admin')
@admin_required
def admin_dashboard():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 统计数据
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'user'")
    total_users = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'banned'")
    banned_users = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tasks")
    total_tasks = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'completed'")
    completed_tasks = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'complaint'")
    complaint_tasks = cursor.fetchone()[0]
    
    cursor.execute("SELECT SUM(balance) FROM users WHERE role != 'admin'")
    total_balance = cursor.fetchone()[0] or 0
    
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE DATE(created_at) = DATE('now')")
    today_tasks = cursor.fetchone()[0]
    
    # 今日交易额
    cursor.execute("""
        SELECT SUM(amount) FROM transactions 
        WHERE DATE(created_at) = DATE('now') 
        AND type IN ('task_payment', 'task_refund')
    """)
    today_transactions = cursor.fetchone()[0] or 0
    
    conn.close()
    
    return render_template('admin/dashboard.html',
                         total_users=total_users,
                         banned_users=banned_users,
                         total_tasks=total_tasks,
                         completed_tasks=completed_tasks,
                         complaint_tasks=complaint_tasks,
                         total_balance=total_balance,
                         today_tasks=today_tasks,
                         today_transactions=today_transactions)


@app.route('/admin/users')
@admin_required
def admin_users():
    page = request.args.get('page', 1, type=int)
    limit = 20
    offset = (page - 1) * limit
    
    users = db.get_all_users(limit, offset)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM users WHERE role != 'admin'")
    total_users = cursor.fetchone()[0]
    total_pages = (total_users + limit - 1) // limit
    conn.close()
    
    return render_template('admin/users.html', 
                         users=users, 
                         page=page, 
                         total_pages=total_pages)


@app.route('/admin/tasks')
@admin_required
def admin_tasks():
    page = request.args.get('page', 1, type=int)
    limit = 20
    offset = (page - 1) * limit
    
    status_filter = request.args.get('status', 'all')
    
    tasks = db.get_all_tasks_paginated(limit, offset, status_filter if status_filter != 'all' else None)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    if status_filter != 'all':
        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = ?", (status_filter,))
    else:
        cursor.execute("SELECT COUNT(*) FROM tasks")
        
    total_tasks = cursor.fetchone()[0]
    total_pages = (total_tasks + limit - 1) // limit
    conn.close()
    
    return render_template('admin/tasks.html', 
                         tasks=tasks, 
                         page=page, 
                         total_pages=total_pages,
                         status_filter=status_filter)

@app.route('/admin/complaints')
@admin_required
def admin_complaints():
    complaints = db.get_all_complaints()
    return render_template('admin/complaints.html', complaints=complaints)

@app.route('/admin/transactions')
@admin_required
def admin_transactions():
    page = request.args.get('page', 1, type=int)
    limit = 20
    offset = (page - 1) * limit
    
    transactions = db.get_all_transactions(limit, offset)
    
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 1. 统计交易总数（仅此一项）
    cursor.execute("SELECT COUNT(*) FROM transactions")
    total_count = cursor.fetchone()[0]
    
    # 2. 计算分页
    total_pages = (total_count + limit - 1) // limit
    
    conn.close()
    
    return render_template('admin/transactions.html', 
                         transactions=transactions,
                         page=page,
                         total_pages=total_pages,
                         total_count=total_count)

# ====== 管理员API路由 ======
@app.route('/api/admin/update_balance', methods=['POST'])
@admin_required
def api_admin_update_balance():
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'message': '参数不能为空'})
        
        user_id = data.get('user_id')
        amount_str = data.get('amount', '')
        credit_change_str = data.get('credit_change', '')  # 添加信用分字段
        reason = data.get('reason', '').strip()
        
        if not user_id:
            return jsonify({'success': False, 'message': '用户ID不能为空'})
        
        # 检查是否至少调整了一项
        if not amount_str and not credit_change_str:
            return jsonify({'success': False, 'message': '请至少调整余额或信用分中的一项'})
        
        if not reason:
            return jsonify({'success': False, 'message': '请填写调整原因'})
        
        # 验证用户ID
        try:
            user_id = int(user_id)
        except ValueError:
            return jsonify({'success': False, 'message': '用户ID格式错误'})
        
        success = True
        messages = []
        
        # 调整余额
        if amount_str:
            try:
                amount = float(amount_str)
                if amount == 0:
                    return jsonify({'success': False, 'message': '调整金额不能为0'})
                
                success_balance = db.update_user_balance(user_id, amount, session['user_id'], reason)
                if not success_balance:
                    success = False
                else:
                    messages.append(f"余额{'增加' if amount > 0 else '减少'}¥{abs(amount):.2f}")
            except ValueError:
                return jsonify({'success': False, 'message': '金额格式不正确'})
        
        # 调整信用分
        if credit_change_str:
            try:
                credit_change = int(credit_change_str)
                if credit_change == 0:
                    return jsonify({'success': False, 'message': '信用分调整不能为0'})
                
                success_credit, credit_msg = db.update_credit_score_safe(user_id, credit_change, reason)
                if not success_credit:
                    success = False
                    messages.append(credit_msg)
                else:
                    messages.append(f"信用分{'+' if credit_change > 0 else ''}{credit_change}分")
            except ValueError:
                return jsonify({'success': False, 'message': '信用分格式不正确'})
        
        if success:
            return jsonify({
                'success': True, 
                'message': f"调整成功：{'，'.join(messages)}"
            })
        else:
            return jsonify({'success': False, 'message': '调整失败，请检查数据'})
            
    except Exception as e:
        return jsonify({'success': False, 'message': f'服务器错误: {str(e)}'})

@app.route('/api/admin/resolve_complaint', methods=['POST'])
@admin_required
def api_admin_resolve_complaint():
    """修复后的投诉处理API - 3.3.4 投诉处理"""
    try:
        # 获取参数
        task_id = request.form.get('task_id', type=int)
        result = request.form.get('result')  # 'support' 或 'reject'
        remark = request.form.get('remark', '').strip()
        
        print(f"[DEBUG] 投诉处理请求: task_id={task_id}, result={result}, remark={remark}")
        
        if not task_id or not result:
            return jsonify({'success': False, 'message': '参数不完整'})
        
        if result not in ['support', 'reject']:
            return jsonify({'success': False, 'message': '处理结果无效'})
        
        if not remark:
            return jsonify({'success': False, 'message': '请填写仲裁说明'})
        
        # 获取任务详细信息
        task = db.get_task_by_id(task_id)
        if not task:
            return jsonify({'success': False, 'message': '任务不存在'})
        
        print(f"[DEBUG] 任务状态: {task['status']}")
        
        # 检查任务状态是否为投诉中
        if task['status'] != 'complaint':
            return jsonify({'success': False, 'message': f'该任务不在投诉处理状态（当前状态: {task.get("status")}'})
        
        # 使用final_price，如果没有则使用price
        process_amount = task.get('final_price', task['price'])
        print(f"[DEBUG] 处理金额: {process_amount} (final_price: {task.get('final_price')}, price: {task['price']})")
        
        # 获取数据库连接（使用自己的连接，不依赖db模块的连接）
        conn = get_db_connection()
        cursor = conn.cursor()
        
        try:
            # 开始事务
            cursor.execute("BEGIN TRANSACTION")
            
            if result == 'support':  # 支持投诉
                print(f"[DEBUG] 支持投诉，退款给发布者 {task['publisher_id']} 金额 {process_amount}")
                
                # 1. 退款给发布者
                cursor.execute(
                    "UPDATE users SET balance = balance + ? WHERE id = ?",
                    (process_amount, task['publisher_id'])
                )
                
                # 检查更新是否成功
                if cursor.rowcount == 0:
                    raise Exception("发布者退款失败")
                
                # 2. 记录资金流水
                cursor.execute('''
                    INSERT INTO transactions 
                    (user_id, amount, type, description, admin_id, task_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ''', (
                    task['publisher_id'], 
                    process_amount, 
                    'complaint_refund', 
                    f"投诉成立退款 - {remark}",
                    session['user_id'],
                    task_id
                ))
                
                # 3. 扣跑腿员信用分 (-5)
                cursor.execute("""
                    UPDATE users 
                    SET credit_score = MAX(0, credit_score - 5) 
                    WHERE id = ?
                """, (task['acceptor_id'],))
                
                # 记录信用分变动
                cursor.execute('''
                    INSERT INTO credit_history 
                    (user_id, change_amount, new_score, reason, created_at)
                    VALUES (?, ?, (SELECT credit_score FROM users WHERE id = ?), ?, CURRENT_TIMESTAMP)
                ''', (task['acceptor_id'], -5, task['acceptor_id'], 
                      f"投诉成立：任务#{task_id} - {remark}"))
                
                # 4. 更新任务状态为"投诉成立"
                cursor.execute(
                    "UPDATE tasks SET status = 'complaint_supported' WHERE id = ?",
                    (task_id,)
                )
                
                # 5. 记录投诉处理结果
                cursor.execute('''
                    INSERT INTO complaint_resolutions 
                    (task_id, admin_id, result, remark, created_at)
                    VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ''', (task_id, session['user_id'], 'supported', remark))
                
                message = f"投诉成立，已退款¥{process_amount:.2f}给发布者，跑腿员信用分-5"
                
            else:  # 驳回投诉
                print(f"[DEBUG] 驳回投诉，支付给跑腿员 {task['acceptor_id']} 金额 {process_amount}")
                
                # 1. 支付给跑腿员
                cursor.execute(
                    "UPDATE users SET balance = balance + ? WHERE id = ?",
                    (process_amount, task['acceptor_id'])
                )
                
                # 检查更新是否成功
                if cursor.rowcount == 0:
                    raise Exception("跑腿员支付失败")
                
                # 2. 记录资金流水
                cursor.execute('''
                    INSERT INTO transactions 
                    (user_id, amount, type, description, admin_id, task_id, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ''', (
                    task['acceptor_id'], 
                    process_amount, 
                    'complaint_payment', 
                    f"投诉驳回支付 - {remark}",
                    session['user_id'],
                    task_id
                ))
                
                # 3. 扣发布者信用分 (-1)
                cursor.execute("""
                    UPDATE users 
                    SET credit_score = MAX(0, credit_score - 1) 
                    WHERE id = ?
                """, (task['publisher_id'],))
                
                # 记录信用分变动
                cursor.execute('''
                    INSERT INTO credit_history 
                    (user_id, change_amount, new_score, reason, created_at)
                    VALUES (?, ?, (SELECT credit_score FROM users WHERE id = ?), ?, CURRENT_TIMESTAMP)
                ''', (task['publisher_id'], -1, task['publisher_id'], 
                      f"投诉驳回：任务#{task_id} - {remark}"))
                
                # 4. 更新任务状态为"已完成"
                cursor.execute(
                    "UPDATE tasks SET status = 'completed' WHERE id = ?",
                    (task_id,)
                )
                
                # 5. 记录投诉处理结果
                cursor.execute('''
                    INSERT INTO complaint_resolutions 
                    (task_id, admin_id, result, remark, created_at)
                    VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ''', (task_id, session['user_id'], 'rejected', remark))
                
                message = f"投诉已驳回，已支付¥{process_amount:.2f}给跑腿员，发布者信用分-1"
            
            # 提交事务
            conn.commit()
            print(f"[DEBUG] 投诉处理成功: {message}")
            success = True
            
        except Exception as e:
            # 回滚事务
            conn.rollback()
            print(f"[ERROR] 投诉处理事务失败: {str(e)}")
            import traceback
            traceback.print_exc()
            success = False
            message = f"处理失败：{str(e)}"
        finally:
            conn.close()
        
        return jsonify({'success': success, 'message': message})
        
    except Exception as e:
        print(f"[ERROR] 投诉处理异常: {str(e)}")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'服务器错误: {str(e)}'})


@app.route('/api/admin/manual_confirm', methods=['POST'])
@admin_required
def api_admin_manual_confirm():
    success_count = db.auto_confirm_pending_orders()
    return jsonify({
        'success': True,
        'message': f'成功自动确认{success_count}个超时订单'
    })

@app.route('/api/admin/manual_cancel_expired', methods=['POST'])
@admin_required
def api_admin_manual_cancel_expired():
    """管理员手动执行过期任务取消"""
    expired_count = db.auto_cancel_expired_pending_tasks()
    return jsonify({
        'success': True,
        'message': f'成功取消{expired_count}个已过期任务'
    })

@app.route('/api/admin/manual_settle_tasks', methods=['POST'])
@admin_required
def api_admin_manual_settle_tasks():
    """管理员手动执行任务结算"""
    settled_count = db.auto_confirm_pending_orders()
    return jsonify({
        'success': True,
        'message': f'成功结算{settled_count}个超时订单'
    })

@app.route('/api/task/<int:task_id>/details')
@admin_required
def api_task_details(task_id):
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
        WHERE t.id = ?
    ''', (task_id,))
    
    task = cursor.fetchone()
    conn.close()
    
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'})
    
    # 格式化任务详情HTML
    status_mapping = {
        'pending': '待接单',
        'accepted': '已接单',
        'in_progress': '进行中',
        'pending_confirmation': '待确认',
        'completed': '已完成',
        'cancelled': '已取消',
        'complaint': '投诉中',
        'complaint_supported': '投诉成立',
        'complaint_rejected': '投诉驳回'
    }
    
    status_text = status_mapping.get(task['status'], task['status'])
    
    html_content = f"""
    <div style="padding: 20px;">
        <h4>任务详情 #{task['id']}</h4>
        <div class="row">
            <div class="col-md-6">
                <table class="table table-borderless">
                    <tr>
                        <th width="120">任务标题:</th>
                        <td>{task['title']}</td>
                    </tr>
                    <tr>
                        <th>发布者:</th>
                        <td>{task['publisher_name'] or '未知'}</td>
                    </tr>
                    <tr>
                        <th>接受者:</th>
                        <td>{task['acceptor_name'] or '未接单'}</td>
                    </tr>
                    <tr>
                        <th>任务价格:</th>
                        <td>¥{task['price']:.2f}</td>
                    </tr>
                    <tr>
                        <th>最终价格:</th>
                        <td>¥{task.get('final_price', task['price']):.2f}</td>
                    </tr>
                </table>
            </div>
            <div class="col-md-6">
                <table class="table table-borderless">
                    <tr>
                        <th width="120">任务状态:</th>
                        <td>
                            <span class="badge badge-secondary">{status_text}</span>
                        </td>
                    </tr>
                    <tr>
                        <th>起始地点:</th>
                        <td>{task['location_from']}</td>
                    </tr>
                    <tr>
                        <th>目标地点:</th>
                        <td>{task['location_to']}</td>
                    </tr>
                    <tr>
                        <th>截止时间:</th>
                        <td>{task['deadline']}</td>
                    </tr>
                    <tr>
                        <th>紧急任务:</th>
                        <td>{'是' if task.get('is_urgent') else '否'}</td>
                    </tr>
                </table>
            </div>
        </div>
        
        <h5>任务描述</h5>
        <div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            {task['description'] or '无描述'}
        </div>
        
        {f'<h5>完成证明</h5><div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin-bottom: 20px;">{task["proof_text"] or "无文字证明"}</div>' if task['proof_text'] else ''}
        
        {f'<div style="margin-top: 10px;"><img src="{task["proof_image"]}" style="max-width: 100%; max-height: 300px;"></div>' if task.get('proof_image') else ''}
        
        {f'<h5>投诉内容</h5><div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin-top: 20px;">{task["complaint_text"]}</div>' if task.get('complaint_text') else ''}
    </div>
    """
    
    return jsonify({'success': True, 'html': html_content})


@app.route('/api/task/<int:task_id>/detail')
@login_required
def api_task_detail(task_id):
    task = db.get_task_by_id(task_id)
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'})
    
    # 检查用户是否有权限查看
    user_id = session['user_id']
    if task['publisher_id'] != user_id and task['acceptor_id'] != user_id and session.get('role') != 'admin':
        return jsonify({'success': False, 'message': '无权查看此任务'})
    
    return jsonify({'success': True, 'task': task})

# ====== 错误处理路由 ======
@app.errorhandler(404)
def page_not_found(e):
    return render_template('error/404.html'), 404


@app.errorhandler(500)
def internal_server_error(e):
    return render_template('error/500.html'), 500


@app.errorhandler(413)
def request_entity_too_large(e):
    return jsonify({'success': False, 'message': '文件大小超过限制（最大5MB）'}), 413


# ====== 应用入口 ======
if __name__ == '__main__':
    db.init_db()
    start_background_tasks()  # 启动后台定时任务
    app.run(debug=True, port=5001)