-- 统一实例承载三套系统，避免多实例抢 3306
CREATE DATABASE IF NOT EXISTS netops DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS nud DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE IF NOT EXISTS sys DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

-- 业务账号：只授权三套系统库，避免各服务用 root
CREATE USER IF NOT EXISTS 'netops'@'%' IDENTIFIED BY 'change-me-db-password';
GRANT ALL PRIVILEGES ON netops.* TO 'netops'@'%';
GRANT ALL PRIVILEGES ON nud.* TO 'netops'@'%';
GRANT ALL PRIVILEGES ON sys.* TO 'netops'@'%';
FLUSH PRIVILEGES;
