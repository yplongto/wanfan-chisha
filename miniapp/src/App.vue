<script setup lang="ts">
import { onLaunch } from '@dcloudio/uni-app'
import { isIOSPlatform } from '@/utils/platform'

onLaunch(() => {
  const ios = isIOSPlatform()
  console.log(`[JiRenShiGuang] Booted on ${ios ? 'iOS (virtual-pay guard active)' : 'Android/Other'}`)
})
</script>

<style>
/* 全局安全区与双端统一排版底座 */
page {
  background-color: #faf8f5;
  color: #1c1917;
  font-size: 28rpx;
  line-height: 1.5;
  padding-bottom: env(safe-area-inset-bottom);
}

.card {
  background: #ffffff;
  border-radius: 24rpx;
  padding: 28rpx;
  margin-bottom: 24rpx;
  box-shadow: 0 4rpx 20rpx rgba(28, 25, 23, 0.04);
}

.btn-primary {
  background: #d95d39;
  color: #ffffff;
  border-radius: 999rpx;
  font-weight: 600;
  text-align: center;
  padding: 22rpx 36rpx;
}
</style>
