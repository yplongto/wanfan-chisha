<script setup lang="ts">
import { onLaunch } from '@dcloudio/uni-app'
import { isIOSPlatform } from '@/utils/platform'

onLaunch(() => {
  const ios = isIOSPlatform()
  console.log(`[JiRenShiGuang V1.0] Booted on ${ios ? 'iOS (virtual-pay guard active)' : 'Android/Other'}`)
})
</script>

<style>
/* 几人食光 V1.0 全局烹饪美学色板与 iOS/Android 安全区底座 */
page {
  background-color: #faf8f4;
  color: #1c1917;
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
  border: 1rpx solid #ece8df;
  box-shadow: 0 6rpx 24rpx rgba(28, 25, 23, 0.04);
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
  background: #d65a31;
  color: #ffffff;
  border-radius: 999rpx;
  font-weight: 600;
  font-size: 28rpx;
  text-align: center;
  padding: 22rpx 36rpx;
}

.btn-secondary {
  background: #f3efe6;
  color: #1c1917;
  border-radius: 999rpx;
  font-weight: 600;
  font-size: 26rpx;
  text-align: center;
  padding: 18rpx 30rpx;
}

.btn-sage {
  background: #2d6a4f;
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
  color: #1c1917;
}

.muted-text {
  font-size: 24rpx;
  color: #78716c;
}
</style>
