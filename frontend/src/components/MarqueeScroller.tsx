const LOGOS = [
  { name: 'Procure', src: 'https://www.svgl.app/library/procure.svg', gradient: 'linear-gradient(135deg, #3b82f6, #1d4ed8)' },
  { name: 'Shopify', src: 'https://www.svgl.app/library/shopify.svg', gradient: 'linear-gradient(135deg, #facc15, #eab308)' },
  { name: 'Blender', src: 'https://www.svgl.app/library/blender.svg', gradient: 'linear-gradient(135deg, #60a5fa, #2563eb)' },
  { name: 'Figma', src: 'https://www.svgl.app/library/figma.svg', gradient: 'linear-gradient(135deg, #a78bfa, #7c3aed)' },
  { name: 'Spotify', src: 'https://www.svgl.app/library/spotify.svg', gradient: 'linear-gradient(135deg, #f472b6, #ec4899)' },
  { name: 'Lottielab', src: 'https://www.svgl.app/library/lottie.svg', gradient: 'linear-gradient(135deg, #facc15, #22c55e)' },
  { name: 'Google Cloud', src: 'https://www.svgl.app/library/google-cloud.svg', gradient: 'linear-gradient(135deg, #93c5fd, #60a5fa)' },
  { name: 'Bing', src: 'https://www.svgl.app/library/bing.svg', gradient: 'linear-gradient(135deg, #67e8f9, #22d3ee)' },
]

export function MarqueeScroller() {
  const doubled = [...LOGOS, ...LOGOS]

  return (
    <div
      className="mt-10 relative"
      style={{
        maskImage: 'linear-gradient(to right, transparent, black 12%, black 88%, transparent)',
        WebkitMaskImage: 'linear-gradient(to right, transparent, black 12%, black 88%, transparent)',
      }}
    >
      <div
        className="flex gap-4 w-max"
        style={{
          animation: 'marquee-scroll 30s linear infinite',
        }}
      >
        {doubled.map((logo, i) => (
          <div
            key={i}
            className="group relative h-24 w-40 shrink-0 flex items-center justify-center rounded-full bg-white border border-slate-200/60 shadow-sm hover:border-slate-300 transition-all overflow-hidden cursor-pointer"
          >
            {/* Gradient overlay */}
            <div
              className="absolute inset-0 scale-150 opacity-0 group-hover:scale-100 group-hover:opacity-100 transition-all duration-300 ease-out"
              style={{ background: logo.gradient }}
            />
            {/* Logo image */}
            <img
              src={logo.src}
              alt={logo.name}
              className="relative z-10 h-10 w-auto object-contain group-hover:brightness-0 group-hover:invert transition-all duration-300"
            />
          </div>
        ))}
      </div>

      <style>{`
        @keyframes marquee-scroll {
          0%   { transform: translateX(0); }
          100% { transform: translateX(-50%); }
        }
        .group:hover .group-hover\\:brightness-0 { filter: brightness(0) invert(1); }
      `}</style>
    </div>
  )
}
