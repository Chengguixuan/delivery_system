// main.js - 通用JavaScript功能

document.addEventListener('DOMContentLoaded', function() {
    console.log('校园跑腿系统已加载');
    
    // 自动关闭flash消息
    const flashMessages = document.querySelectorAll('.flash');
    flashMessages.forEach(flash => {
        setTimeout(() => {
            flash.style.opacity = '0';
            flash.style.transition = 'opacity 0.5s';
            setTimeout(() => flash.remove(), 500);
        }, 3000);
    });
    
    // 表单提交确认
    const confirmForms = document.querySelectorAll('form[data-confirm]');
    confirmForms.forEach(form => {
        form.addEventListener('submit', function(e) {
            const message = this.getAttribute('data-confirm');
            if (message && !confirm(message)) {
                e.preventDefault();
            }
        });
    });
    
    // 密码显示/隐藏切换
    const passwordToggles = document.querySelectorAll('.password-toggle');
    passwordToggles.forEach(toggle => {
        toggle.addEventListener('click', function() {
            const input = this.previousElementSibling;
            if (input.type === 'password') {
                input.type = 'text';
                this.innerHTML = '<i class="fas fa-eye-slash"></i>';
            } else {
                input.type = 'password';
                this.innerHTML = '<i class="fas fa-eye"></i>';
            }
        });
    });
});

// 通用API请求函数
async function makeRequest(url, method = 'GET', data = null) {
    const options = {
        method: method,
        headers: {
            'Content-Type': 'application/json',
        }
    };
    
    if (data) {
        options.body = JSON.stringify(data);
    }
    
    try {
        const response = await fetch(url, options);
        return await response.json();
    } catch (error) {
        console.error('请求失败:', error);
        return { success: false, message: '网络请求失败' };
    }
}

// 显示消息
function showMessage(message, type = 'success') {
    const messageDiv = document.createElement('div');
    messageDiv.className = `flash flash-${type}`;
    messageDiv.textContent = message;
    
    const container = document.querySelector('.container') || document.body;
    const firstChild = container.firstChild;
    if (firstChild) {
        container.insertBefore(messageDiv, firstChild);
    } else {
        container.appendChild(messageDiv);
    }
    
    setTimeout(() => {
        messageDiv.remove();
    }, 3000);
}

// 验证表单
function validateForm(form) {
    let isValid = true;
    const inputs = form.querySelectorAll('input[required], select[required], textarea[required]');
    
    inputs.forEach(input => {
        input.classList.remove('error');
        const errorSpan = input.nextElementSibling?.classList.contains('form-error') 
            ? input.nextElementSibling 
            : null;
        
        if (!input.value.trim()) {
            isValid = false;
            input.classList.add('error');
            if (errorSpan) {
                errorSpan.textContent = '此字段为必填项';
            }
        }
    });
    
    return isValid;
}

function resolveComplaint(taskId) {
    $('#resolve_task_id').val(taskId);
    $('#resolveModal').modal('show');
}

function submitComplaintResolution() {
    let formData = $('#resolveForm').serialize();
    
    $.ajax({
        url: '/api/admin/resolve_complaint',
        type: 'POST',
        data: formData,
        success: function(response) {
            if (response.success) {
                alert('处理成功');
                location.reload();
            } else {
                alert('处理失败: ' + response.message);
            }
        }
    });
}

// 加载动画
function showLoading(element) {
    const originalContent = element.innerHTML;
    element.innerHTML = '<i class="fas fa-spinner fa-spin"></i> 处理中...';
    element.disabled = true;
    return originalContent;
}

function hideLoading(element, originalContent) {
    element.innerHTML = originalContent;
    element.disabled = false;
}