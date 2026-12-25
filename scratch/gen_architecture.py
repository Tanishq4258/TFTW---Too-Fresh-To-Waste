import os
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import matplotlib.patches as patches

os.environ['MPLCONFIGDIR'] = os.path.join(os.getcwd(), 'scratch')

fig = plt.figure(figsize=(15, 8.5), dpi=220)
ax = fig.add_subplot(111)
ax.set_xlim(0, 1500)
ax.set_ylim(0, 850)
ax.axis('off')

fig.patch.set_facecolor('#FFFFFF')
ax.set_facecolor('#FFFFFF')

# Title
ax.text(750, 805, 'Client–Server Architecture of PLENTI', ha='center', va='center', 
        fontsize=22, fontweight='bold', color='#0F172A', family='serif')

def draw_box(x, y, w, h, title, subtitle, bg_color, border_color, title_color='#0F172A'):
    # Card shadow
    shadow = patches.FancyBboxPatch((x+3, y-3), w, h, boxstyle="round,pad=0,rounding_size=12",
                                   facecolor='#E2E8F0', edgecolor='none', zorder=1)
    ax.add_patch(shadow)
    
    # Main Box
    box = patches.FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0,rounding_size=12",
                                facecolor=bg_color, edgecolor=border_color, linewidth=2, zorder=2)
    ax.add_patch(box)
    
    if subtitle:
        ax.text(x + w/2, y + h/2 + 18, title, ha='center', va='center', 
                fontsize=13, fontweight='bold', color=title_color, zorder=3, family='sans-serif')
        ax.text(x + w/2, y + h/2 - 16, subtitle, ha='center', va='center', 
                fontsize=10.5, color='#334155', zorder=3, family='sans-serif', multialignment='center')
    else:
        ax.text(x + w/2, y + h/2, title, ha='center', va='center', 
                fontsize=14, fontweight='bold', color=title_color, zorder=3, family='sans-serif', multialignment='center')

# Draw Architecture Blocks
# 1. Client Web Frontend (Top Left)
draw_box(60, 460, 360, 220, 'Client Web Frontend', 
         '(Customer / Business Partner /\nPlatform Admin Web App)', '#DBEAFE', '#2563EB', '#1E3A8A')

# 2. Django Backend API (Top Center)
draw_box(560, 460, 380, 220, 'Django REST Framework Backend API', 
         '(Validation, Business Logic, JWT Auth,\nAtomic Transactions, Role Permissions)', '#DCFCE7', '#16A34A', '#14532D')

# 3. PostgreSQL Database (Top Right)
draw_box(1080, 460, 360, 220, 'PostgreSQL Database', 
         '(Relational Tables, ACID Guarantees,\nUsers, Listings, Orders, Payments)', '#FEF3C7', '#D97706', '#78350F')

# 4. Google Sign-In (Bottom Left)
draw_box(60, 110, 360, 190, 'Google Identity Services', 
         '(Google Sign-In / OAuth 2.0\nCustomer & Merchant SSO)', '#EDE9FE', '#7C3AED', '#4C1D95')

# 5. Django Channels WebSockets (Bottom Center)
draw_box(560, 110, 380, 190, 'Django Channels & ASGI', 
         '(WebSockets Server, Real-time Alerts,\nListing Inventory & Order Updates)', '#FCE7F3', '#DB2777', '#831843')

# 6. Razorpay Gateway (Bottom Right)
draw_box(1080, 110, 360, 190, 'Razorpay Payment Gateway', 
         '(Test Mode API, UPI / Cards / Netbanking,\nWebhook Verification & Refunds)', '#F1F5F9', '#475569', '#0F172A')

# Connector helper
def draw_arrow(p1, p2, label, label_pos=(0.5, 0.5), rad=0, bidirectional=False):
    style = "<->" if bidirectional else "->"
    ax.annotate(
        '', xy=p2, xytext=p1,
        arrowprops=dict(
            arrowstyle=style + ",head_width=0.45,head_length=0.7",
            color='#1E293B', lw=2.2,
            connectionstyle=f"arc3,rad={rad}",
            shrinkA=8, shrinkB=8
        ),
        zorder=4
    )
    if label:
        mx = p1[0] + (p2[0] - p1[0]) * label_pos[0]
        my = p1[1] + (p2[1] - p1[1]) * label_pos[1]
        bbox_props = dict(boxstyle="round,pad=0.3", fc="#FFFFFF", ec="#CBD5E1", lw=1.2)
        ax.text(mx, my, label, ha="center", va="center", size=9.5, fontweight="bold",
                color="#0F172A", bbox=bbox_props, zorder=5, family='sans-serif')

# Connectors:
# Client <-> Django REST API
draw_arrow((420, 570), (560, 570), 'HTTP / JSON\n(REST APIs + JWT)', label_pos=(0.5, 0.5), bidirectional=True)

# Django REST API <-> PostgreSQL
draw_arrow((940, 570), (1080, 570), 'Read / Write\n(SQL Transactions)', label_pos=(0.5, 0.5), bidirectional=True)

# Google Sign-In -> Client
draw_arrow((240, 300), (240, 460), 'OAuth Token Exchange', label_pos=(0.5, 0.5))

# Django REST API <-> Django Channels WebSockets
draw_arrow((750, 460), (750, 300), 'Real-time Event Dispatch', label_pos=(0.5, 0.5), bidirectional=True)

# Razorpay -> Django REST API
draw_arrow((1260, 300), (940, 480), 'Payment Signatures\n& Webhooks', label_pos=(0.42, 0.42))

# Subtitle footer
ax.text(750, 45, 'Figure 5.1: Client–Server Architecture of PLENTI', ha='center', va='center', 
        fontsize=13, fontweight='bold', color='#1E293B', family='serif')

plt.tight_layout()
out_file = os.path.join(os.getcwd(), 'report_diagrams', 'Figure_5_1_System_Architecture.png')
plt.savefig(out_file, dpi=220, facecolor='#FFFFFF', bbox_inches='tight')
print(f"Generated: {out_file}")
