<script setup lang="ts">
import { onLaunch } from '@dcloudio/uni-app'
import { isIOSPlatform } from '@/utils/platform'

onLaunch(() => {
  const ios = isIOSPlatform()
  console.log(`[WanFanChiSha V1.0] Booted on ${ios ? 'iOS (virtual-pay guard active)' : 'Android/Other'}`)
})
</script>

<style>
/* 全局色板与安全区 */
page {
  background-color: #f5f7f6;
  color: #1e293b;
  font-size: 28rpx;
  line-height: 1.55;
  font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif;
  padding-bottom: env(safe-area-inset-bottom);
}

.page-wrap {
  padding: 24rpx;
  padding-bottom: calc(36rpx + env(safe-area-inset-bottom));
}

.card {
  background: #ffffff;
  border-radius: 24rpx;
  padding: 28rpx;
  margin-bottom: 24rpx;
  border: 1rpx solid #e6ece8;
  box-shadow: 0 4rpx 16rpx rgba(30, 41, 59, 0.03);
}

.row-between {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.row-wrap {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12rpx;
}

.btn-primary {
  background: #2f855a;
  color: #ffffff;
  border-radius: 999rpx;
  font-weight: 600;
  font-size: 28rpx;
  text-align: center;
  padding: 22rpx 36rpx;
}

.btn-secondary {
  background: #eff5f1;
  color: #1e293b;
  border-radius: 999rpx;
  font-weight: 600;
  font-size: 26rpx;
  text-align: center;
  padding: 18rpx 30rpx;
}

.btn-sage {
  background: #2f855a;
  color: #ffffff;
  border-radius: 999rpx;
  font-weight: 600;
  font-size: 26rpx;
  text-align: center;
  padding: 18rpx 30rpx;
}

.section-title {
  font-size: 31rpx;
  font-weight: 700;
  color: #1e293b;
}

.muted-text {
  font-size: 24rpx;
  color: #64748b;
}
</style>
