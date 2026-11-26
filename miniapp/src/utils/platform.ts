/**
 * 兼容 iOS 与 Android 微信小程序双端差异及合规授权接力工具类
 */

export interface PlatformRelayTarget {
  platform_id: 'xiaoxiang' | 'dingdong' | 'hema'
  platform_name: string
  jump_mode: 'wx_miniprogram' | 'app_scheme_or_clipboard'
  wx_app_id?: string | null
  wx_path?: string | null
  relay_instruction: string
}

/**
 * 识别当前是否为 iOS 平台（用于遵守微信小程序 iOS 虚拟支付限制规范）
 */
export function isIOSPlatform(): boolean {
  const sys = uni.getSystemInfoSync()
  return (sys.platform || '').toLowerCase() === 'ios'
}

/**
 * 厨房跟做模式：开启/关闭屏幕常亮，避免用户手湿手油触碰手机屏幕
 */
export function toggleCookingWakeLock(keepOn: boolean): void {
  uni.setKeepScreenOn({
    keepScreenOn: keepOn,
    fail: () => {
      // H5 预览环境降级静默忽略
    },
  })
}

/**
 * 合规方案授权 1：请求用户授权地理位置，用于校准所在城市生鲜参考菜价与后续周边联盟领券
 */
export function requestAuthorizedLocation(): Promise<{ lat: number; lng: number } | null> {
  return new Promise((resolve) => {
    uni.getLocation({
      type: 'gcj02',
      success: (res) => resolve({ lat: res.latitude, lng: res.longitude }),
      fail: () => {
        uni.showToast({
          title: '未开启定位，已使用标准城市参考菜价',
          icon: 'none',
        })
        resolve(null)
      },
    })
  })
}

/**
 * 合规方案授权 2：剪贴板精准关键词写入 + 一键唤起小象超市/叮咚买菜小程序（盒马引导复制清单去 App）
 */
export function relayToGroceryPlatform(
  target: PlatformRelayTarget,
  clipboardText: string,
): void {
  uni.setClipboardData({
    data: clipboardText,
    showToast: false,
    success: () => {
      if (target.jump_mode === 'wx_miniprogram' && target.wx_app_id) {
        uni.showModal({
          title: `前往「${target.platform_name}」采购`,
          content: target.relay_instruction,
          confirmText: '立即前往',
          cancelText: '稍后',
          success: (modalRes) => {
            if (modalRes.confirm && target.wx_app_id) {
              uni.navigateToMiniProgram({
                appId: target.wx_app_id,
                path: target.wx_path || undefined,
                fail: () => {
                  uni.showToast({
                    title: '搜索词已复制，请在微信搜索对应小程序粘贴加购',
                    icon: 'none',
                  })
                },
              })
            }
          },
        })
      } else {
        uni.showModal({
          title: '采购清单已复制',
          content: target.relay_instruction,
          confirmText: '我知道了',
          showCancel: false,
        })
      }
    },
  })
}
