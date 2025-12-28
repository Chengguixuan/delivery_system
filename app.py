from flask import Flask, render_template, request, jsonify, redirect, url_for, session, flash
import database as db
from datetime import datetime

app = Flask(__name__)
app.secret_key = 'campus_delivery_system_secret_key_2025'
app.config['PERMANENT_SESSION_LIFETIME'] = 3600  # 会话1小时过期

from functools import wraps
import sqlite3

def get_db_connection():
    """获取数据库连接"""
    conn = sqlite3.connect('campus.db')
    conn.row_factory = sqlite3.Row
    return conn

# 路由：首页
@app.route('/')
def home():
    if 'user_id' in session:

        if session.get('role') == 'admin':
            return redirect(url_for('admin_dashboard'))

        return render_template('index.html', 
                             is_logged_in=True,
                             username=session.get('username'))
    
    return render_template('index.html', is_logged_in=False)

# 路由：显示登录页面
@app.route('/login')
def show_login():
    if 'user_id' in session:
        return redirect(url_for('home'))
    return render_template('login.html')

# 路由：显示注册页面
@app.route('/register')
def show_register():
    if 'user_id' in session:
        return redirect(url_for('home'))
    return render_template('register.html')

# 路由：用户登录API
@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')
    
    # 调用 database.py 中的函数
    success, message, user_data = db.verify_user(username, password)
    
    if success:
        session['user_id'] = user_data['id']
        session['username'] = user_data['username']
        session['role'] = user_data['role']
        session['credit_score'] = user_data['credit_score']
        session['balance'] = user_data['balance']
        session.permanent = True  # 启用持久会话
    
    return jsonify({'success': success, 'message': message})

# 路由：用户注册API
@app.route('/api/register', methods=['POST'])
def api_register():
    data = request.get_json()
    username = data.get('username')
    password = data.get('password')
    
    # 调用 database.py 中的函数
    success, message = db.create_user(username, password)
    
    # 如果注册成功，自动登录
    if success:
        login_success, login_message, user_data = db.verify_user(username, password)
        if login_success:
            session['user_id'] = user_data['id']
            session['username'] = user_data['username']
            session['role'] = user_data['role']
            session['credit_score'] = user_data['credit_score']
            session['balance'] = user_data['balance']
            session.permanent = True
    
    return jsonify({'success': success, 'message': message})

# 路由：退出登录
@app.route('/logout')
def logout():
    session.clear()
    flash('您已成功退出登录')
    return redirect(url_for('home'))

# 路由：个人中心
@app.route('/profile')
def profile():
    if 'user_id' not in session:
        flash('请先登录')
        return redirect(url_for('show_login'))
    
    user_data = db.get_user_by_id(session['user_id'])
    return render_template('profile.html', user=user_data)

# 路由：任务大厅
@app.route('/task_hall')
def task_hall():
    if 'user_id' not in session:
        flash('请先登录')
        return redirect(url_for('show_login'))
    
    # 排除用户自己发布的任务
    tasks = db.get_available_tasks(exclude_user_id=session['user_id'])
    return render_template('task_hall.html', tasks=tasks)

# 路由：发布任务页面
@app.route('/create_task')
def create_task_page():
    if 'user_id' not in session:
        flash('请先登录')
        return redirect(url_for('show_login'))
    
    # 检查用户是否可以发布任务
    can_publish, message = db.can_user_publish_task(session['user_id'])
    if not can_publish:
        flash(message)
        return redirect(url_for('profile'))
    
    return render_template('create_task.html')

# 路由：发布任务API
@app.route('/api/create_task', methods=['POST'])
def api_create_task():
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    can_publish, message = db.can_user_publish_task(session['user_id'])
    if not can_publish:
        return jsonify({'success': False, 'message': message})

    data = request.get_json()
    title = data.get('title')
    description = data.get('description')
    price = data.get('price')
    location_from = data.get('location_from')
    location_to = data.get('location_to')
    deadline = data.get('deadline')
    
    # 验证数据
    if not all([title, description, price, location_from, location_to]):
        return jsonify({'success': False, 'message': '请填写所有必填项'})
    
    try:
        price = float(price)
        if price <= 0:
            return jsonify({'success': False, 'message': '报酬必须大于0'})
    except ValueError:
        return jsonify({'success': False, 'message': '报酬格式不正确'})
    
    # 验证地点格式
    if '选择' in location_from or '选择' in location_to:
        return jsonify({'success': False, 'message': '请完整选择地点信息'})
    
    success, message = db.create_task(
        title, description, price, location_from, 
        location_to, deadline, session['user_id']
    )
    
    return jsonify({'success': success, 'message': message})

# 路由：接取任务API
@app.route('/api/task/<int:task_id>/accept', methods=['POST'])
def api_accept_task(task_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    success, message = db.accept_task(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})

# 路由：我的任务列表
@app.route('/my_tasks')
def my_tasks():
    if 'user_id' not in session:
        flash('请先登录')
        return redirect(url_for('show_login'))
    
    # 获取用户作为发布者和接取者的任务
    published_tasks = db.get_user_tasks_as_publisher(session['user_id'])
    accepted_tasks = db.get_user_tasks_as_acceptor(session['user_id'])
    
    return render_template('my_tasks.html', 
                         published_tasks=published_tasks,
                         accepted_tasks=accepted_tasks)

# 路由：开始任务API
@app.route('/api/task/<int:task_id>/start', methods=['POST'])
def api_start_task(task_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    success, message = db.start_task(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})

# 路由：完成任务API
@app.route('/api/task/<int:task_id>/complete', methods=['POST'])
def api_complete_task(task_id):
    print(f"\n[DEBUG] 接收到完成任务请求，任务ID: {task_id}")

    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})

    try:
        # 1. 从表单获取文本
        proof_text = request.form.get('proof_text', '')
        
        # 2. 从文件上传获取图片
        proof_image = ''
        if 'proof_image' in request.files:
            image_file = request.files['proof_image']
            if image_file.filename != '':
                # 将文件内容读取为字节，然后转换为base64字符串
                import base64
                image_data = image_file.read()
                # 将图片转换为前端可显示的 Data URL 格式
                proof_image = f"data:{image_file.mimetype};base64,{base64.b64encode(image_data).decode('utf-8')}"
                print(f"[DEBUG] 已接收图片文件: {image_file.filename}, 大小: {len(image_data)} 字节")
        
        print(f"[DEBUG] 凭证文本: {proof_text[:100]}...")
        print(f"[DEBUG] 图片数据长度: {len(proof_image)} 字符")

        # 3. 调用数据库函数
        success, message = db.complete_task(task_id, session['user_id'], proof_text, proof_image)
        return jsonify({'success': success, 'message': message})

    except Exception as e:
        print(f"\n[!!!] 服务器内部错误:")
        import traceback
        traceback.print_exc()
        return jsonify({'success': False, 'message': f'服务器处理失败: {str(e)}'})

# 路由：发布者取消任务API
@app.route('/api/task/<int:task_id>/cancel_by_publisher', methods=['POST'])
def api_cancel_by_publisher(task_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    success, message = db.cancel_task_by_publisher(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})

# 路由：跑腿员取消/放弃任务API
@app.route('/api/task/<int:task_id>/cancel_by_acceptor', methods=['POST'])
def api_cancel_by_acceptor(task_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    success, message = db.cancel_task_by_acceptor(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})

# 路由：确认订单完成API
@app.route('/api/task/<int:task_id>/confirm', methods=['POST'])
def api_confirm_task(task_id):
    """确认订单完成"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    # 使用修复后的函数
    success, message = db.confirm_task_completion_simple(task_id, session['user_id'])
    
    if success:
        # 更新session余额
        user_data = db.get_user_by_id(session['user_id'])
        session['balance'] = user_data['balance']
    
    return jsonify({'success': success, 'message': message})

# 路由：投诉API
@app.route('/api/task/<int:task_id>/complaint', methods=['POST'])
def api_complaint_task(task_id):
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    success, message = db.file_complaint(task_id, session['user_id'])
    return jsonify({'success': success, 'message': message})

# 在 app.py 中添加管理员装饰器
from functools import wraps

def admin_required(f):
    """管理员权限验证装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        print(f"DEBUG admin_required: user_id={session.get('user_id')}, role={session.get('role')}")
        
        if 'user_id' not in session:
            print("用户未登录，重定向到登录")
            flash('请先登录', 'error')
            # 使用直接的URL路径，避免url_for可能的问题
            return redirect('/login')
        
        if session.get('role') != 'admin':
            print(f"用户不是管理员，角色是: {session.get('role')}")
            flash('需要管理员权限', 'error')
            return redirect('/task_hall')
        
        print("管理员验证通过")
        return f(*args, **kwargs)
    return decorated_function

print(f"=== Flask启动完成 ===")
print(f"注册的路由数量: {len(app.url_map._rules)}")
print(f"/admin 路由端点: {app.view_functions.get('admin_dashboard')}")


# 管理员后台首页
@app.route('/admin')
@admin_required
def admin_dashboard():
    """管理员后台首页"""
    print(f"DEBUG: 访问/admin，用户ID: {session.get('user_id')}，角色: {session.get('role')}")  # 添加这行
    # 获取统计数据
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 用户统计
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'user'")
    total_users = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM users WHERE role = 'banned'")
    banned_users = cursor.fetchone()[0]
    
    # 任务统计
    cursor.execute("SELECT COUNT(*) FROM tasks")
    total_tasks = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'completed'")
    completed_tasks = cursor.fetchone()[0]
    
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE status = 'complaint'")
    complaint_tasks = cursor.fetchone()[0]
    
    # 资金统计
    cursor.execute("SELECT SUM(balance) FROM users")
    total_balance = cursor.fetchone()[0] or 0
    
    # 近期活跃
    cursor.execute("SELECT COUNT(*) FROM tasks WHERE DATE(created_at) = DATE('now')")
    today_tasks = cursor.fetchone()[0]
    
    conn.close()
    
    return render_template('admin/dashboard.html',
                         total_users=total_users,
                         banned_users=banned_users,
                         total_tasks=total_tasks,
                         completed_tasks=completed_tasks,
                         complaint_tasks=complaint_tasks,
                         total_balance=total_balance,
                         today_tasks=today_tasks)

# 用户管理
@app.route('/admin/users')
@admin_required
def admin_users():
    """用户管理页面"""
    page = request.args.get('page', 1, type=int)
    limit = 20
    offset = (page - 1) * limit
    
    users = db.get_all_users(limit, offset)
    
    # 计算总页数
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM users")
    total_users = cursor.fetchone()[0]
    total_pages = (total_users + limit - 1) // limit
    conn.close()
    
    return render_template('admin/users.html', 
                         users=users, 
                         page=page, 
                         total_pages=total_pages)

# 任务管理
@app.route('/admin/tasks')
@admin_required
def admin_tasks():
    """任务管理页面"""
    page = request.args.get('page', 1, type=int)
    limit = 20
    offset = (page - 1) * limit
    
    tasks = db.get_all_tasks_paginated(limit, offset)
    
    # 计算总页数
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT COUNT(*) FROM tasks")
    total_tasks = cursor.fetchone()[0]
    total_pages = (total_tasks + limit - 1) // limit
    conn.close()
    
    return render_template('admin/tasks.html', 
                         tasks=tasks, 
                         page=page, 
                         total_pages=total_pages)

# 投诉处理
@app.route('/admin/complaints')
@admin_required
def admin_complaints():
    """投诉处理页面"""
    complaints = db.get_all_complaints()
    return render_template('admin/complaints.html', complaints=complaints)

# 交易记录
@app.route('/admin/transactions')
@admin_required
def admin_transactions():
    """交易记录页面"""
    transactions = db.get_recent_transactions()
    return render_template('admin/transactions.html', transactions=transactions)

# 用户详情
@app.route('/admin/user/<int:user_id>')
@admin_required
def admin_user_detail(user_id):
    """用户详情页面"""
    user = db.get_user_by_id(user_id)
    if not user:
        flash('用户不存在', 'error')
        return redirect(url_for('admin_users'))
    
    # 获取用户的任务历史
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # 发布的任务
    cursor.execute('''
        SELECT * FROM tasks 
        WHERE publisher_id = ? 
        ORDER BY created_at DESC 
        LIMIT 10
    ''', (user_id,))
    published_tasks = cursor.fetchall()
    
    # 接受的任务
    cursor.execute('''
        SELECT * FROM tasks 
        WHERE acceptor_id = ? 
        ORDER BY created_at DESC 
        LIMIT 10
    ''', (user_id,))
    accepted_tasks = cursor.fetchall()
    
    # 交易记录
    cursor.execute('''
        SELECT * FROM transactions 
        WHERE user_id = ? 
        ORDER BY created_at DESC 
        LIMIT 10
    ''', (user_id,))
    transactions = cursor.fetchall()
    
    conn.close()
    
    return render_template('admin/user_detail.html',
                         user=user,
                         published_tasks=published_tasks,
                         accepted_tasks=accepted_tasks,
                         transactions=transactions)

# 管理员API路由
@app.route('/api/admin/update_balance', methods=['POST'])
@admin_required
def api_admin_update_balance():
    """管理员调整用户余额和信用分"""
    user_id = request.form.get('user_id', type=int)
    amount_str = request.form.get('amount', '').strip()  # 获取字符串
    credit_change = request.form.get('credit_change', 0, type=int)
    reason = request.form.get('reason', '').strip()
    
    if not user_id:
        return jsonify({'success': False, 'message': '参数不完整'})
    
    # 处理amount参数：空字符串表示不调整余额
    amount = 0.0
    if amount_str:
        try:
            amount = float(amount_str)
        except ValueError:
            return jsonify({'success': False, 'message': '金额格式不正确'})
    
    # 验证至少调整一项
    if amount == 0 and credit_change == 0:
        return jsonify({'success': False, 'message': '请至少调整余额或信用分中的一项'})
    
    # 验证调整原因
    if not reason:
        return jsonify({'success': False, 'message': '请填写调整原因'})
    
    # 调整余额（如果有）
    if amount != 0:
        success_balance = db.update_user_balance(user_id, amount, session['user_id'], reason)
        if not success_balance:
            return jsonify({'success': False, 'message': '余额调整失败'})
    else:
        success_balance = True
    
    # 调整信用分（如果有）
    if credit_change != 0:
        success_credit, credit_msg = db.update_credit_score_safe(user_id, credit_change, reason)
        if not success_credit:
            return jsonify({'success': False, 'message': credit_msg})
    else:
        success_credit = True
        credit_msg = ""
    
    # 构建成功消息
    message_parts = []
    if amount != 0:
        message_parts.append(f"余额{'增加' if amount > 0 else '减少'}¥{abs(amount):.2f}")
    if credit_change != 0:
        message_parts.append(f"信用分{'+' if credit_change > 0 else ''}{credit_change}分")
    
    return jsonify({
        'success': True, 
        'message': f"调整成功：{', '.join(message_parts)}"
    })

@app.route('/api/admin/resolve_complaint', methods=['POST'])
@admin_required
def api_admin_resolve_complaint():
    """处理投诉"""
    if request.method != 'POST':
        return jsonify({'success': False, 'message': '方法不允许'})
    
    task_id = request.form.get('task_id', type=int)
    result = request.form.get('result')
    credit_publisher = request.form.get('credit_publisher', 0, type=int)
    credit_acceptor = request.form.get('credit_acceptor', 0, type=int)
    remark = request.form.get('remark', '')
    
    if not task_id or not result:
        return jsonify({'success': False, 'message': '参数不完整'})
    
    success = db.resolve_complaint(task_id, session['user_id'], result, 
                                  credit_publisher, credit_acceptor, remark)
    
    if success:
        return jsonify({'success': True, 'message': '投诉处理成功'})
    else:
        return jsonify({'success': False, 'message': '投诉处理失败'})

@app.route('/api/task/<int:task_id>/details')
@admin_required
def api_task_details(task_id):
    """获取任务详情"""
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
    
    # 生成HTML内容
    html_content = f"""
    <div style="padding: 20px;">
        <h4>{task['title']}</h4>
        <table class="table table-borderless">
            <tr>
                <th width="120">任务ID:</th>
                <td>{task['id']}</td>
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
                <td>¥{task['final_price'] or task['price']:.2f}</td>
            </tr>
            <tr>
                <th>任务状态:</th>
                <td>
                    <span class="task-status status-{task['status']}">{task['status']}</span>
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
                <td>{task['deadline'] or '无'}</td>
            </tr>
            <tr>
                <th>创建时间:</th>
                <td>{task['created_at']}</td>
            </tr>
        </table>
        
        <h5>任务描述</h5>
        <div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin-bottom: 20px;">
            {task['description'] or '无描述'}
        </div>
        
        {f'<h5>完成证明</h5><div style="background: #f8f9fa; padding: 15px; border-radius: 5px;">{task["proof_text"] or "无文字证明"}</div>' if task['proof_text'] else ''}
        
        {f'<h5>投诉内容</h5><div style="background: #f8f9fa; padding: 15px; border-radius: 5px; margin-top: 20px;">{task["complaint_text"]}</div>' if task.get('complaint_text') else ''}
    </div>
    """
    
    return jsonify({'success': True, 'html': html_content})

@app.route('/api/task/<int:task_id>/detail')
def api_task_detail(task_id):
    """获取任务详情（普通用户用）"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'})
    
    task = db.get_task_by_id(task_id)
    if not task:
        return jsonify({'success': False, 'message': '任务不存在'})
    
    # 返回JSON数据，不是HTML
    return jsonify({'success': True, 'task': task})

@app.route('/api/admin/transaction/<int:trans_id>/details')
@admin_required
def api_transaction_details(trans_id):
    """获取交易详情"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT 
            t.*,
            u.username,
            a.username as admin_username
        FROM transactions t
        LEFT JOIN users u ON t.user_id = u.id
        LEFT JOIN users a ON t.admin_id = a.id
        WHERE t.id = ?
    ''', (trans_id,))
    
    transaction = cursor.fetchone()
    conn.close()
    
    if not transaction:
        return jsonify({'success': False, 'message': '交易记录不存在'})
    
    # 交易类型映射
    type_mapping = {
        'task_payment': '任务支付',
        'task_refund': '任务退款',
        'admin_adjustment': '管理员调整',
        'complaint_refund': '投诉退款',
        'complaint_payment': '投诉支付'
    }
    
    html_content = f"""
    <div style="padding: 20px;">
        <h4>交易详情 #{transaction['id']}</h4>
        <table class="table table-borderless">
            <tr>
                <th width="150">交易ID:</th>
                <td>{transaction['id']}</td>
            </tr>
            <tr>
                <th>用户:</th>
                <td>{transaction['username'] or '用户' + str(transaction['user_id'])}</td>
            </tr>
            <tr>
                <th>交易金额:</th>
                <td>
                    <span style="font-weight: bold; font-size: 1.2em; color: {'#27ae60' if transaction['amount'] > 0 else '#e74c3c'}">
                        {'+' if transaction['amount'] > 0 else ''}¥{transaction['amount']:.2f}
                    </span>
                </td>
            </tr>
            <tr>
                <th>交易类型:</th>
                <td>
                    <span class="badge badge-primary">
                        {type_mapping.get(transaction['type'], transaction['type'])}
                    </span>
                </td>
            </tr>
            <tr>
                <th>处理管理员:</th>
                <td>{transaction['admin_username'] or '系统自动'}</td>
            </tr>
            <tr>
                <th>关联任务:</th>
                <td>
                    {f'<a href="#" onclick="showTaskDetails({transaction["task_id"]})">任务#{transaction["task_id"]}</a>' if transaction['task_id'] else '无'}
                </td>
            </tr>
            <tr>
                <th>交易时间:</th>
                <td>{transaction['created_at']}</td>
            </tr>
        </table>
        
        <h5>交易描述</h5>
        <div style="background: #f8f9fa; padding: 15px; border-radius: 5px;">
            {transaction['description'] or '无描述信息'}
        </div>
    </div>
    """
    
    return jsonify({'success': True, 'html': html_content})

@app.errorhandler(404)
def page_not_found(e):
    """404页面处理器"""
    print(f"404错误 - 请求路径: {request.path}")
    print(f"可用路由: {[rule.rule for rule in app.url_map.iter_rules() if rule.rule.startswith('/admin')]}")
    return f"404 - 页面未找到<br>请求路径: {request.path}<br>可用/admin路由: {[rule.rule for rule in app.url_map.iter_rules() if 'admin' in rule.endpoint]}", 404

@app.route('/api/task/<int:task_id>/revoke', methods=['POST'])
def revoke_task(task_id):
    """撤销已发布但未被接取的任务（待接取状态）"""
    if 'user_id' not in session:
        return jsonify({'success': False, 'message': '请先登录'}), 401
    
    # 调用 database.py 中的函数
    success, message = db.revoke_task(task_id, session['user_id'])
    
    if success:
        return jsonify({'success': True, 'message': message})
    else:
        return jsonify({'success': False, 'message': message}), 400
@app.route('/debug/db/status')
def debug_db_status():
    """检查数据库状态"""
    try:
        conn = db.get_db_connection()
        cursor = conn.cursor()
        
        # 检查WAL模式
        cursor.execute('PRAGMA journal_mode')
        journal_mode = cursor.fetchone()[0]
        
        # 检查同步模式
        cursor.execute('PRAGMA synchronous')
        synchronous = cursor.fetchone()[0]
        
        # 检查表状态
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = [row[0] for row in cursor.fetchall()]
        
        # 检查活跃任务
        cursor.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('waiting_confirm', 'in_progress')")
        active_tasks = cursor.fetchone()[0]
        
        conn.close()
        
        return jsonify({
            'journal_mode': journal_mode,
            'synchronous': synchronous,
            'tables_count': len(tables),
            'active_tasks': active_tasks,
            'status': 'OK'
        })
        
    except Exception as e:
        return jsonify({'status': 'ERROR', 'error': str(e)})

if __name__ == '__main__':
    # 启动时检查数据库
    try:
        print("=== 检查数据库状态 ===")
        import requests
        response = requests.get('http://localhost:5001/debug/db/status')
        print(f"数据库状态: {response.json()}")
    except:
        print("无法检查数据库状态")
    
    db.init_db()
    app.run(debug=True, port=5001)

if __name__ == '__main__':
    db.init_db()
    app.run(debug=True, port=5001)  # 添加port=5001